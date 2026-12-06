"""Approval and menu cards, newline keys (Shift+Enter on Windows), Ctrl+C, help."""
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

from textual import events

from App.cli import args as cli_args
from tests.test_tui_chat import ScriptSession, capture_toasts, delta, ev
from tests.test_tui_home import temp_settings

HEADER = 'Verna wants to run: file_ops (write) -> x.txt'


def confirm(cid, **args):
    return ev('confirm', id=cid, name='file_ops', args={'action': 'write', 'path': 'x.txt', **args})


class GatedSession(ScriptSession):
    """A ``{'kind': 'gate'}`` script item blocks the turn until ``gate`` is set."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.gate = threading.Event()
        self.at_gate = threading.Event()

    def run_turn(self, text, *, on_event, **kwargs):
        def gated(item):
            if item['kind'] == 'gate':
                self.at_gate.set()
                self.gate.wait(5)
            on_event(item)
        return super().run_turn(text, on_event=gated, **kwargs)


class ModalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp_settings(self)

    def app(self, session, **options):
        from App.tui.app import VernaApp
        return VernaApp(session, cli_args.Options(**options))

    async def wait_for(self, pilot, condition, timeout=5.0):
        deadline = time.monotonic() + timeout
        while not condition():
            if time.monotonic() > deadline:
                self.fail('timed out waiting for the app')
            await pilot.pause(0.02)
        await pilot.pause()

    async def start(self, app, pilot, text='go'):
        await pilot.pause()
        await pilot.press(*text)
        await pilot.press('enter')

    def notes(self, app):
        from App.tui.widgets import StatusNote
        return [n.plain for n in app.chat.transcript.query(StatusNote)]

    def card(self, app, request_id=None):
        card = app.active_card()
        if card is None or (request_id is not None and card.request_id != request_id):
            return None
        return card

    async def test_approval_card_header_and_keys(self):
        from App.tui.cards import ApprovalCard
        session = ScriptSession([confirm('c1', content='hello\nworld'), confirm('c2'), confirm('c3'),
                                 confirm('c4'), delta('done')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await self.start(app, pilot)
            cards = []
            for n, key in enumerate(('y', 'a', 'n', 'escape')):
                await self.wait_for(pilot, lambda: self.card(app, f'c{n + 1}') is not None)
                card = self.card(app)
                self.assertIsInstance(card, ApprovalCard)
                self.assertIn(HEADER, card.header)
                hints = '   '.join(f'{k} {label}' for k, label in card.hint_keys())
                self.assertIn('y once   a always for ', hints)
                self.assertTrue(hints.endswith('n no'), hints)
                self.assertIn('waiting on you', app.screen.query_one('#hints').plain)
                if n == 0:
                    self.assertIn('hello', card.plain)
                cards.append(card)
                await pilot.press(key)
            await self.wait_for(pilot, lambda: app.turns_finished == 1)
            self.assertEqual(session.answers, ['yes', 'conversation', 'no', 'no'])
            self.assertIsNone(app.active_card())
            marks = [c.plain.split(' ')[0] for c in cards]
            self.assertEqual(marks, ['✓', '✓', '✗', '✗'])
            self.assertEqual(cards[0].plain, '✓ allowed once: file_ops (write) -> x.txt')
            self.assertTrue(cards[1].plain.startswith('✓ allowed for this conversation: '))
            self.assertTrue(all('\n' not in c.plain for c in cards))

    async def test_confirm_preview_diff_and_command(self):
        from App.tui.cards import preview
        lines = preview({'name': 'file_ops', 'args': {'edits': [{'find': 'old', 'replacement': 'new'}]}})
        self.assertIn(('add', '+new'), lines)
        self.assertIn(('remove', '-old'), lines)
        self.assertEqual(preview({'name': 'run_command', 'args': {'command': 'pytest -q'}}),
                         [('command', '$ pytest -q')])
        session = ScriptSession([ev('confirm', id='c1', name='run_command', args={'command': 'pytest -q'})])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await self.start(app, pilot)
            await self.wait_for(pilot, lambda: self.card(app) is not None)
            self.assertIn('$ pytest -q', self.card(app).plain)
            with tempfile.TemporaryDirectory() as shots:  # Never write into the working directory.
                app.save_screenshot('approval-card.svg', path=shots)
            await pilot.press('n')
            await self.wait_for(pilot, lambda: app.turns_finished == 1)

    async def test_menu_card_choose_custom_and_escape(self):
        session = ScriptSession([
            ev('menu', id='m1', question='Pick a colour', options=['red', 'green']),
            ev('menu', id='m2', question='Or your own', options=['red'], allow_custom=True),
            ev('menu', id='m3', question='Never mind', options=[{'label': 'x'}]),
            ev('menu', id='m4', question='By number', options=['one', 'two', 'three']),
        ])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await self.start(app, pilot)
            await self.wait_for(pilot, lambda: self.card(app, 'm1') is not None)
            self.assertIn('Pick a colour', self.card(app).question)
            await pilot.press('down', 'enter')
            await self.wait_for(pilot, lambda: self.card(app, 'm2') is not None)
            await pilot.press('down', 'enter')  # "type your own answer…"
            prompt = app.screen.query_one('#prompt')
            await self.wait_for(pilot, lambda: 'your answer' in str(prompt.placeholder))
            await pilot.press(*'blue', 'enter')
            await self.wait_for(pilot, lambda: self.card(app, 'm3') is not None)
            await pilot.press('escape')
            await self.wait_for(pilot, lambda: self.card(app, 'm4') is not None)
            await pilot.press('3')
            await self.wait_for(pilot, lambda: app.turns_finished == 1)
            self.assertEqual(session.answers, ['green', 'blue', None, 'three'])
            self.assertEqual(len(session.calls), 1)  # The custom answer was not sent as a message.

    async def test_expired_request_collapses_card(self):
        from App.tui.cards import Card
        session = ScriptSession([confirm('c1'), ev('menu', id='m1', question='Q', options=['a'])])
        app = self.app(session)
        toasts = capture_toasts(app)
        async with app.run_test(size=(100, 30)) as pilot:
            await self.start(app, pilot)
            await self.wait_for(pilot, lambda: self.card(app, 'c1') is not None)
            threading.Thread(target=session.on_expired, args=('c1',)).start()  # Reader thread.
            await self.wait_for(pilot, lambda: self.card(app, 'm1') is not None)
            threading.Thread(target=session.on_expired, args=('m1',)).start()
            await self.wait_for(pilot, lambda: app.turns_finished == 1)
            self.assertEqual(session.answers, ['no', None])
            self.assertEqual([c.plain for c in app.chat.transcript.query(Card)], ['expired', 'expired'])
            self.assertEqual(self.notes(app).count('That request expired.'), 0)  # The cards say it.
            self.assertEqual(toasts.count('That request expired.'), 2)  # Also as toasts.

    async def test_request_closed_before_it_opens_is_not_shown(self):
        from App.tui.bridge import ConfirmRequest
        session = ScriptSession([delta('x')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await app.show_chat()
            session.on_expired('c9')  # The host closed it before its request reached the app.
            await pilot.pause()
            answers = []
            app.post_message(ConfirmRequest({'id': 'c9', 'name': 'file_ops', 'args': {}}, answers.append))
            await self.wait_for(pilot, lambda: answers)
            self.assertEqual(answers, ['no'])
            self.assertEqual(self.notes(app).count('That request expired.'), 1)

    async def test_confirm_preempts_open_modal(self):
        from App.tui.modals import HelpModal
        session = GatedSession([ev('gate'), confirm('c1')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await self.start(app, pilot)
            await self.wait_for(pilot, lambda: session.at_gate.is_set())
            await pilot.press('f1')
            await self.wait_for(pilot, lambda: isinstance(app.screen, HelpModal))
            session.gate.set()
            await self.wait_for(pilot, lambda: self.card(app) is not None)
            self.assertFalse(any(isinstance(s, HelpModal) for s in app.screen_stack))
            await pilot.press('y')
            await self.wait_for(pilot, lambda: app.turns_finished == 1)
            self.assertEqual(session.answers, ['yes'])

    async def test_ctrl_c_answers_no_and_cancel_closes_card(self):
        session = ScriptSession([confirm('c1'), confirm('c2')], block=True)
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await self.start(app, pilot)
            await self.wait_for(pilot, lambda: self.card(app, 'c1') is not None)
            await pilot.press('ctrl+c')  # On a card: no.
            await self.wait_for(pilot, lambda: self.card(app, 'c2') is not None)
            app.runner.cancel()  # Cancelled while the card waits: answered 'no'.
            await self.wait_for(pilot, lambda: session.answers == ['no', 'no'])
            app.runner.cancel()  # Second cancel: the turn ends.
            await self.wait_for(pilot, lambda: app.turns_finished == 1)
            self.assertIsNone(app.active_card())
            self.assertIsNone(app._request)

    async def test_card_keys_do_not_eat_typed_text(self):
        session = GatedSession([ev('gate'), confirm('c1'), delta('ok')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await self.start(app, pilot)
            await self.wait_for(pilot, lambda: session.at_gate.is_set())
            await pilot.press(*'hello')
            session.gate.set()
            await self.wait_for(pilot, lambda: self.card(app) is not None)
            prompt = app.screen.query_one('#prompt')
            self.assertIn('tab to answer', app.screen.query_one('#hints').plain)
            await pilot.press('y')
            await pilot.pause()
            self.assertEqual(prompt.text, 'helloy')
            self.assertEqual(session.answers, [])
            await pilot.press('backspace', 'tab', 'y')
            await self.wait_for(pilot, lambda: session.answers == ['yes'])
            await pilot.pause()
            self.assertEqual(prompt.text, 'hello')
            self.assertIs(app.focused, prompt)

    async def test_cancel_with_open_card_replies_default_once(self):
        session = ScriptSession([confirm('c1')], block=True)
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await self.start(app, pilot)
            await self.wait_for(pilot, lambda: self.card(app) is not None)
            await pilot.press('escape')  # The card's default: no.
            await self.wait_for(pilot, lambda: session.answers == ['no'])
            await pilot.press('escape')  # Now it interrupts.
            await self.wait_for(pilot, lambda: session.cancels >= 1)
            await pilot.press('escape')
            await self.wait_for(pilot, lambda: app.turns_finished == 1)
            self.assertEqual(session.answers, ['no'])
            self.assertIs(app.focused, app.screen.query_one('#prompt'))

    async def test_deny_asks_for_an_optional_reason(self):
        session = ScriptSession([confirm('c1')], block=True)
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await self.start(app, pilot)
            await self.wait_for(pilot, lambda: self.card(app) is not None)
            await pilot.press('n')
            prompt = app.screen.query_one('#prompt')
            await self.wait_for(pilot, lambda: 'say why' in str(prompt.placeholder))
            session.release.set()
            session.cancels = 2
            await self.wait_for(pilot, lambda: app.turns_finished == 1)
            self.assertNotIn('say why', str(prompt.placeholder))

    async def test_theme_switch_with_card_and_group(self):
        from App.tui.work import ToolGroup
        session = ScriptSession([ev('tool', name='read_file', done=False, detail='{"path": "a.py"}'),
                                 confirm('c1')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await self.start(app, pilot)
            await self.wait_for(pilot, lambda: self.card(app) is not None)
            card, group = self.card(app), app.chat.transcript.query_one(ToolGroup)
            before = (card.plain, group.lines[0].plain.split()[1])
            app.theme = 'verna-light'
            await pilot.pause()
            self.assertEqual((card.plain, group.lines[0].plain.split()[1]), before)
            await pilot.press('y')
            await self.wait_for(pilot, lambda: app.turns_finished == 1)

    async def test_ctrl_c_while_busy_cancels_and_twice_on_empty_quits(self):
        session = ScriptSession([delta('x')], block=True)
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await self.start(app, pilot)
            await self.wait_for(pilot, lambda: session.calls and app.runner.busy)
            await pilot.press('ctrl+c')
            await self.wait_for(pilot, lambda: session.cancels == 1)
            await pilot.press('ctrl+c')
            await self.wait_for(pilot, lambda: app.turns_finished == 1)
            await pilot.press(*'draft')
            await pilot.press('ctrl+c')  # Text in the box: clears it.
            await pilot.pause()
            self.assertEqual(app.screen.query_one('#prompt').text, '')
            self.assertTrue(app.is_running)
            await pilot.press('ctrl+c')
            await pilot.pause()
            self.assertTrue(app.is_running)
            await pilot.press('ctrl+c')  # Twice within 2 s on an empty box: quit.
            await pilot.pause()
            self.assertFalse(app.is_running)

    async def test_ctrl_c_presses_far_apart_do_not_quit(self):
        session = ScriptSession()
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            with mock.patch('App.tui.app.clock', side_effect=[100.0, 103.0]):
                await pilot.press('ctrl+c')
                await pilot.press('ctrl+c')
            await pilot.pause()
            self.assertTrue(app.is_running)

    async def test_ctrl_j_and_alt_enter_insert_newline(self):
        session = ScriptSession()
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await pilot.press('a', 'ctrl+j', 'b', 'alt+enter', 'c', 'shift+enter', 'd')
            await pilot.pause()
            self.assertEqual(app.screen.query_one('#prompt').text, 'a\nb\nc\nd')
            self.assertEqual(session.calls, [])

    async def test_paste_multiline_does_not_send(self):
        session = ScriptSession()
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            prompt = app.screen.query_one('#prompt')
            app.post_message(events.Paste('line one\nline two\n'))  # As the driver does.
            await pilot.pause()
            self.assertEqual(prompt.text, 'line one\nline two\n')
            self.assertEqual(session.calls, [])

    @unittest.skipUnless(os.name == 'nt', "Textual's Windows console driver")
    async def test_shift_enter_inserts_newline(self):
        """A Shift+Enter console input record goes through Textual's Windows input thread
        (patched by install_shift_enter) and arrives as a newline, not a send."""
        from textual.drivers import win32
        from App.tui import keys

        def record(char, vk, shift=False):
            rec = win32.INPUT_RECORD()
            rec.EventType = 0x0001
            key = rec.Event.KeyEvent
            key.bKeyDown = True
            key.wRepeatCount = 1
            key.wVirtualKeyCode = vk
            key.uChar.UnicodeChar = char
            key.dwControlKeyState = keys.SHIFT_PRESSED if shift else 0
            return rec

        batch = [record('a', 0x41), record('\r', keys.VK_RETURN, shift=True), record('b', 0x42)]

        class FakeKernel:
            def ReadConsoleInputW(self, handle, records_ref, length, count_ref):
                for i, rec in enumerate(batch):
                    records_ref._obj[i] = rec
                count_ref._obj.value = len(batch)
                return 1

        exit_event = threading.Event()
        calls = []

        def wait_for_handles(handles, timeout=-1):
            calls.append(1)
            if len(calls) > 1:
                exit_event.set()
                return None
            return handles[0]

        produced = []
        with mock.patch.object(win32, 'KERNEL32', FakeKernel()), \
                mock.patch.object(win32, 'wait_for_handles', wait_for_handles), \
                mock.patch.object(win32, 'GetStdHandle', lambda _n: 1):
            self.assertTrue(keys.install_shift_enter())
            self.assertTrue(keys.install_shift_enter())  # Idempotent.
            monitor = win32.EventMonitor(None, mock.Mock(), exit_event, produced.append)
            monitor.run()
        self.assertEqual([e.key for e in produced if isinstance(e, events.Key)], ['a', 'ctrl+j', 'b'])

        session = ScriptSession()
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            for event in produced:
                app.post_message(event)
            await pilot.pause()
            self.assertEqual(app.screen.query_one('#prompt').text, 'a\nb')
            self.assertEqual(session.calls, [])

    async def test_f1_opens_help(self):
        from App.tui.modals import HelpModal
        app = self.app(ScriptSession())
        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            await pilot.press('f1')
            await self.wait_for(pilot, lambda: isinstance(app.screen, HelpModal))
            text = app.screen.text
            for key in ('Enter', 'Shift+Enter', 'Ctrl+J', 'Alt+Enter', 'Tab', 'Ctrl+P', 'Ctrl+T', 'Ctrl+O',
                        'Ctrl+D', 'Ctrl+C', 'Esc', 'F1', 'Ctrl+G', 'Ctrl+L', 'Ctrl+K', '1–3'):
                self.assertIn(key, text)
            self.assertIn('finder', text)
            self.assertIn('glance', text)
            self.assertNotIn('side panel', text)
            self.assertNotIn('command palette', text)
            await pilot.press('escape')
            await self.wait_for(pilot, lambda: not isinstance(app.screen, HelpModal))

    async def test_page_keys_scroll_the_transcript(self):
        long_answer = '\n\n'.join(f'Paragraph {n}.' for n in range(120))
        app = self.app(ScriptSession([delta(long_answer)]))
        async with app.run_test(size=(100, 30)) as pilot:
            await self.start(app, pilot)
            await self.wait_for(pilot, lambda: app.turns_finished == 1)
            transcript = app.chat.transcript
            await self.wait_for(pilot, lambda: transcript.max_scroll_y > 40)
            transcript.scroll_end(animate=False)
            await self.wait_for(pilot, lambda: transcript.scroll_y == transcript.max_scroll_y)
            bottom = transcript.scroll_y
            await pilot.press('pageup')
            await self.wait_for(pilot, lambda: transcript.scroll_y < bottom)
            await pilot.press('ctrl+home')
            await self.wait_for(pilot, lambda: transcript.scroll_y == 0)
            await pilot.press('pagedown')
            await self.wait_for(pilot, lambda: transcript.scroll_y > 0)
            await pilot.press('ctrl+end')
            await self.wait_for(pilot, lambda: transcript.scroll_y == transcript.max_scroll_y)
            self.assertTrue(app.chat.query_one('#prompt').has_focus)  # Typing goes on in the box.

    async def test_help_lists_the_app_commands(self):
        from App.tui.app import TUI_COMMANDS
        from App.tui.widgets import CommandOutput
        app = self.app(ScriptSession())
        async with app.run_test(size=(100, 40)) as pilot:
            await self.start(app, pilot, '/help')
            await self.wait_for(pilot, lambda: app.chat is not None and app.chat.is_mounted
                                and any('/theme' in w.text for w in app.chat.transcript.query(CommandOutput)))
            text = '\n'.join(w.text for w in app.chat.transcript.query(CommandOutput))
            self.assertIn('/model', text)  # The CLI's own list is still there.
            for name in TUI_COMMANDS:
                self.assertRegex(text, rf'/{name}\b')


@unittest.skipUnless(os.name == 'nt', "Textual's Windows console driver")
class ShiftEnterPatchTests(unittest.TestCase):
    def test_rewrites_only_modified_enter(self):
        from textual.drivers import win32
        from App.tui import keys
        records = (win32.INPUT_RECORD * 3)()
        for rec, state in zip(records, (keys.SHIFT_PRESSED, 0, keys.LEFT_ALT_PRESSED)):
            rec.EventType = 0x0001
            rec.Event.KeyEvent.bKeyDown = True
            rec.Event.KeyEvent.wVirtualKeyCode = keys.VK_RETURN
            rec.Event.KeyEvent.uChar.UnicodeChar = '\r'
            rec.Event.KeyEvent.dwControlKeyState = state
        keys.rewrite_records(records, 3)
        self.assertEqual([r.Event.KeyEvent.uChar.UnicodeChar for r in records], ['\n', '\r', '\n'])


from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
