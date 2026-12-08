"""Chat screen of the full-screen terminal app: turn bridge, streaming transcript, modes."""
import asyncio
import itertools
import json
import threading
import time
import unittest

from App.cli import args as cli_args
from App.cli.session_types import TurnResult
from tests.test_tui_home import FakeSession, temp_settings, text_of

_SEQ = itertools.count(1)


def ev(event_kind, /, **data):
    return {'seq': next(_SEQ), 'kind': event_kind, 'data': data}


def delta(text):
    return ev('text', kind='delta', text=text)


def tool(name, detail, done=False, status=None):
    data = {'name': name, 'done': done, 'detail': json.dumps(detail) if isinstance(detail, dict) else detail}
    if status is not None:
        data['status'] = status
    return ev('tool', **data)


def capture_toasts(app) -> list:
    """Every ``app.notify`` message, in order (the toasts still show)."""
    toasts = []
    real = app.notify

    def notify(message, *args, **kwargs):
        toasts.append(str(message))
        return real(message, *args, **kwargs)

    app.notify = notify
    return toasts


class ScriptSession(FakeSession):
    """``run_turn`` replays ``script`` (real-shape host events) through the callbacks."""

    def __init__(self, script=(), *, block=False, result=None, **kwargs):
        super().__init__(**kwargs)
        self.script = list(script)
        self.block = block
        self.result = result
        self.calls = []
        self.answers = []
        self.release = threading.Event()
        self.block_seconds = 5

    def run_turn(self, text, *, attachments=(), autonomous=False, permission=None,
                 on_event, on_confirm, on_menu):
        self.calls.append({'text': text, 'attachments': attachments, 'autonomous': autonomous,
                           'permission': permission, 'deep': self.deep_next,
                           'thread': threading.current_thread()})
        self.deep_next = False
        parts = []
        for item in self.script:
            on_event(item)
            data = item['data']
            if item['kind'] == 'text' and data.get('kind') == 'delta':
                parts.append(data['text'])
            elif item['kind'] == 'confirm':
                self.answers.append(on_confirm(data))
            elif item['kind'] == 'menu':
                self.answers.append(on_menu(data))
        if self.block:
            self.release.wait(self.block_seconds)
        if self.result is not None:
            return self.result
        return TurnResult(''.join(parts), 'cancelled' if self.cancels else 'completed')

    def cancel(self):
        self.cancels += 1
        if self.cancels >= 2:
            self.release.set()
        return True


class ChatScreenTests(unittest.IsolatedAsyncioTestCase):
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

    async def send(self, app, pilot, text):
        done = app.turns_finished
        await pilot.press(*text)
        await pilot.press('enter')
        await self.wait_for(pilot, lambda: app.turns_finished > done)
        await pilot.pause()

    def transcript(self, app):
        return app.screen.query_one('#transcript')

    async def test_send_switches_to_chat_and_streams_answer(self):
        from App.tui.chat import ChatScreen
        from App.tui.widgets import AnswerBlock, UserMessage
        session = ScriptSession([delta('Hi '), delta('there')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'hello')
            self.assertIsInstance(app.screen, ChatScreen)
            transcript = self.transcript(app)
            self.assertEqual([u.text for u in transcript.query(UserMessage)], ['hello'])
            answers = list(transcript.query(AnswerBlock))
            self.assertEqual(answers[-1].text, 'Hi there')
            await answers[-1].settle()
            self.assertEqual(answers[-1].source, 'Hi there')
            self.assertEqual(session.calls[0]['text'], 'hello')
            self.assertIsNot(session.calls[0]['thread'], threading.main_thread())
            self.assertEqual(app.screen.query_one('#prompt').text, '')
            self.assertIs(app.focused, app.screen.query_one('#prompt'))
            self.assertFalse(app.runner.busy)
            for selector in ('#ribbon', '#hints', '#sigil'):
                app.screen.query_one(selector)

    async def test_messages_sit_in_turns_with_gutter(self):
        from App.tui.widgets import AnswerBlock, Turn, UserMessage
        app = self.app(ScriptSession([delta('Hi')]))
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'hello')
            turns = list(self.transcript(app).query(Turn))
            self.assertEqual([t.speaker for t in turns], ['you', 'verna'])
            self.assertEqual(turns[0].gutter_text.strip(), 'you')
            self.assertEqual(turns[1].gutter_text.strip(), 'verna')
            self.assertEqual(len(list(turns[0].body.query(UserMessage))), 1)
            self.assertEqual(len(list(turns[1].body.query(AnswerBlock))), 1)

    async def test_resize_switches_gutter(self):
        from App.tui.widgets import Turn
        app = self.app(ScriptSession([delta('Hi')]))
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'hello')
            await pilot.resize_terminal(80, 30)
            await pilot.pause()
            self.assertEqual([t.gutter_text.strip() for t in self.transcript(app).query(Turn)], ['›', '◆'])
            await pilot.resize_terminal(120, 30)
            await pilot.pause()
            self.assertEqual([t.gutter_text.strip() for t in self.transcript(app).query(Turn)], ['you', 'verna'])
            self.assertEqual(len(list(self.transcript(app).query(Turn))), 2)

    async def test_command_output_sits_outside_turns(self):
        from App.tui.widgets import CommandOutput, Turn
        app = self.app(ScriptSession([delta('Hi')]))
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'hello')
            transcript = self.transcript(app)
            out = transcript.command_output('status text')
            await pilot.pause()
            self.assertIs(out.parent, transcript)
            self.assertTrue(out.has_class('unturned'))
            self.assertEqual(len(list(transcript.query(Turn))), 2)

    async def test_thinking_collapses_to_thought_for(self):
        from App.tui.widgets import ThinkingLine
        session = ScriptSession([ev('thought', text='Let me think'), ev('thought', text=' more'),
                                 delta('Answer')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'q')
            line = self.transcript(app).query_one(ThinkingLine)
            self.assertEqual(line.plain, '∴ 0s  Let me think more')
            line.toggle()
            await pilot.pause()
            self.assertEqual(len(line.plain.splitlines()), 2)
            # A live line shows the spinner text, then the latest line of reasoning.
            live = ThinkingLine()
            await self.transcript(app).mount(live)
            self.assertTrue(live.plain.endswith('thinking…'), live.plain)
            live.add('First I look at the tree.')
            live.add(' Then I read VERNA.md')
            self.assertTrue(live.plain.endswith('0s  Then I read VERNA.md'), live.plain)

    def test_first_sentence(self):
        from App.tui.widgets import first_sentence
        self.assertEqual(first_sentence('Look at the tree. Then read it.', 80), 'Look at the tree.')
        self.assertEqual(first_sentence('  spaced   out  ', 80), 'spaced out')
        self.assertEqual(first_sentence('a very long thought without a stop', 12), 'a very long…')
        self.assertEqual(first_sentence('', 20), '')

    def test_sentences_of_a_long_reasoning_match_the_whole_text(self):
        from App.tui import widgets
        first_sentence, last_sentence = widgets.first_sentence, widgets.last_sentence
        long_tail = 'Opening thought. ' + 'word ' * 3000 + 'still going'
        cases = ['Look at the tree. Then read it.', '  a\n\tb.  c!  ', 'x. ' * 2000 + 'end here',
                 long_tail, 'no stop ' * 2000, '. ' * 1500, 'last one.   \n ']
        for text in cases:
            flat = ' '.join(text.split())
            parts = [part for part in widgets._SENTENCE_END.split(flat) if part]
            for width in (5, 40, 100):
                self.assertEqual(first_sentence(text, width),
                                 widgets._clip_to(widgets._SENTENCE_END.split(flat, 1)[0], width))
                self.assertEqual(last_sentence(text, width), widgets._clip_to(parts[-1], width))
        self.assertEqual(last_sentence(long_tail, 30), 'word word word word word word…')

    def test_streamed_text_is_joined_on_read(self):
        from App.tui.widgets import AnswerBlock, ThinkingLine
        line = ThinkingLine()
        for piece in ('a', ' b', '. c'):
            line._parts.append(piece)
        self.assertEqual(line.text, 'a b. c')
        self.assertEqual(line._parts, ['a b. c'])
        answer = AnswerBlock()
        answer.feed('Hel')
        answer.feed('lo')
        self.assertEqual(answer.text, 'Hello')
        answer.reset()
        self.assertEqual(answer.text, '')

    async def test_tools_form_a_tree_then_fold(self):
        from App.tui.work import ToolGroup
        ok_result = {'result_version': 1, 'ok': True, 'status': 'ok', 'data': {'text': 'x'}, 'error': None}
        failed = {'result_version': 1, 'ok': False, 'status': 'error', 'data': {'stdout': '3 failed'},
                  'error': {'code': 'error', 'message': 'exit code 1: 3 failed'}}
        session = ScriptSession([
            tool('read_file', {'path': 'src/app.py'}),
            tool('read_file', ok_result, done=True, status='ok'),
            tool('run_command', {'command': 'pytest -q'}),
            tool('run_command', failed, done=True, status='error'),
            delta('Done.'),
        ])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'run tests')
            transcript = self.transcript(app)
            group = transcript.query_one(ToolGroup)
            self.assertTrue(group.folded)
            self.assertTrue(group.summary_plain.startswith('2 steps · read_file 1 · run_command 1 · '), group.summary_plain)
            self.assertTrue(group.summary_plain.endswith(' · 1 failed'), group.summary_plain)
            self.assertFalse(group.lines[0].display)
            group.toggle()
            await pilot.pause()
            self.assertFalse(group.folded)
            self.assertTrue(group.lines[0].display)
            first, second = (line.plain for line in group.lines)
            self.assertTrue(first.startswith('├ read_file src/app.py'), first)
            self.assertTrue(second.startswith('└ run_command ✗ '), second)
            self.assertIn('pytest', second)
            self.assertIn('exit code 1: 3 failed', second)
            line = transcript.tool_start('grep', '"needle"')
            await pilot.pause()
            self.assertEqual(line.plain, '└ grep "needle"')
            self.assertEqual(len(list(transcript.query(ToolGroup))), 2)

    async def test_whitespace_between_thinking_and_tools_adds_no_block(self):
        from App.tui.widgets import AnswerBlock, ThinkingLine
        from App.tui.work import ToolGroup
        ok_result = {'result_version': 1, 'ok': True, 'status': 'ok', 'data': {'text': 'x'}, 'error': None}
        session = ScriptSession([ev('thought', text='Check the tree'), delta(chr(10) * 2),
                                 tool('read_file', {'path': 'a.py'}), tool('read_file', ok_result, done=True, status='ok'),
                                 delta('Done.')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'q')
            body = self.transcript(app).query_one(ThinkingLine).parent
            kinds = [type(child).__name__ for child in body.children]
            self.assertEqual(kinds[:2], ['ThinkingLine', 'ToolGroup'])
            self.assertEqual([a.text for a in body.query(AnswerBlock)], ['Done.'])
            self.assertEqual(len(list(body.query(ToolGroup))), 1)

    async def test_step_shows_relative_path_and_its_fact(self):
        from App.tui.work import ToolGroup
        import os
        folder = os.path.join('C:' + os.sep, 'projects', 'Zephyr')
        result = {'result_version': 1, 'ok': True, 'status': 'ok', 'error': None,
                  'data': {'path': os.path.join(folder, 'VERNA.md'), 'text': 'a' + chr(10) + 'b' + chr(10)}}
        session = ScriptSession([tool('file_ops', {'action': 'read', 'path': os.path.join(folder, 'VERNA.md')}),
                                 tool('file_ops', result, done=True, status='ok')], folder=folder)
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'q')
            line = self.transcript(app).query_one(ToolGroup).lines[0]
            self.assertTrue(line.plain.startswith('└ file_ops read VERNA.md 2 lines '), line.plain)

    async def test_failed_command_row_is_not_repeated(self):
        from App.tui.work import ToolGroup
        failed = {'result_version': 1, 'ok': False, 'status': 'error', 'error': {'code': 'error', 'message': 'exit code 1'},
                  'data': {'exit_code': 1, 'running': False, 'exit_code_expected': False}}
        session = ScriptSession([tool('run_command', {'argv': ['npm', 'test']}),
                                 tool('run_command', failed, done=True, status='error')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'q')
            group = self.transcript(app).query_one(ToolGroup)
            group.toggle()
            await pilot.pause()
            self.assertEqual(group.lines[0].plain.split(chr(10)), [group.lines[0].plain])  # No second line.
            self.assertTrue(group.lines[0].plain.startswith('└ run_command ✗ npm test exit 1'), group.lines[0].plain)

    async def test_text_between_tools_starts_new_group(self):
        from App.tui.work import ToolGroup
        ok_result = {'result_version': 1, 'ok': True, 'status': 'ok', 'data': {'text': 'x'}, 'error': None}
        session = ScriptSession([
            tool('read_file', {'path': 'a.py'}),
            tool('read_file', ok_result, done=True, status='ok'),
            delta('Now the other one.'),
            tool('read_file', {'path': 'b.py'}),
            tool('read_file', ok_result, done=True, status='ok'),
        ])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'q')
            groups = list(self.transcript(app).query(ToolGroup))
            self.assertEqual(len(groups), 2)
            self.assertTrue(all(g.folded for g in groups))
            self.assertTrue(all(g.summary_plain.startswith('1 step · read_file 1') for g in groups))

    async def test_diff_preview_shows_three_lines(self):
        from App.tui.widgets import ToolBlock
        from App.tui.work import ToolGroup
        diff = '--- a/x.py\n+++ b/x.py\n@@ -1,3 +1,3 @@\n-a\n-b\n-c\n+A\n+B\n+C\n'
        result = {'result_version': 1, 'ok': True, 'status': 'ok', 'error': None,
                  'data': {'path': 'x.py', 'diff': diff}}
        session = ScriptSession([tool('edit_file', {'path': 'x.py'}),
                                 tool('edit_file', result, done=True, status='ok')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'edit')
            group = self.transcript(app).query_one(ToolGroup)
            group.toggle()
            await pilot.pause()
            self.assertIn('+3 −3', group.lines[0].plain)
            block = group.query_one(ToolBlock)
            lines = block.plain.splitlines()
            self.assertEqual(lines[:3], ['-a', '-b', '-c'])
            self.assertEqual(lines[3], '… 3 more lines   ctrl+o')
            block.toggle()
            await pilot.pause()
            self.assertIn('+C', block.plain)

    async def test_ctrl_o_toggles_the_newest_group_after_the_turn(self):
        from App.tui.work import ToolGroup
        ok_result = {'result_version': 1, 'ok': True, 'status': 'ok', 'data': {'text': 'x'}, 'error': None}
        session = ScriptSession([tool('read_file', {'path': 'a.py'}),
                                 tool('read_file', ok_result, done=True, status='ok')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'q')
            group = self.transcript(app).query_one(ToolGroup)
            self.assertTrue(group.folded)
            await pilot.press('ctrl+o')
            await pilot.pause()
            self.assertFalse(group.folded)

    async def test_plan_renders_checklist(self):
        from App.tui.widgets import PlanChecklist, ToolLine
        plan = {'plan': [{'step': 'Read', 'status': 'completed'}, {'step': 'Fix', 'status': 'in_progress'},
                         {'step': 'Test', 'status': 'pending'}]}
        session = ScriptSession([tool('update_plan', plan),
                                 tool('update_plan', 'Plan updated.', done=True, status='ok')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'plan it')
            checklist = self.transcript(app).query_one(PlanChecklist)
            self.assertEqual(checklist.plain.splitlines(), ['● Read', '◐ Fix', '○ Test'])
            self.assertEqual(len(self.transcript(app).query(ToolLine)), 0)

    async def plan_mode(self, app, pilot):
        await pilot.pause()
        await pilot.press('tab', 'tab')
        await pilot.pause()
        self.assertEqual(app.mode, 'plan')

    async def test_plan_turn_ends_with_a_plan_card_and_y_goes_in_auto(self):
        from App.tui.cards import PlanCard
        plan = {'plan': [{'step': 'Add GlanceSheet', 'status': 'pending'}, {'step': 'Delete side.py', 'status': 'pending'}]}
        session = ScriptSession([tool('update_plan', plan), delta('Here is the plan.')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await self.plan_mode(app, pilot)
            await self.send(app, pilot, 'plan it')
            card = self.transcript(app).query_one(PlanCard)
            self.assertIs(app.active_card(), card)
            self.assertIn('1  Add GlanceSheet', card.plain)
            self.assertIn('2  Delete side.py', card.plain)
            self.assertIn('y go, in auto', card.plain)
            session.script = [delta('doing it')]
            await pilot.press('y')
            await self.wait_for(pilot, lambda: app.turns_finished == 2)
            self.assertEqual(app.mode, 'auto')
            self.assertEqual(session.calls[1]['text'], 'Go ahead with the plan.')
            self.assertEqual(card.plain, '→ going ahead in auto')

    async def test_plan_card_without_steps_and_keep_planning(self):
        from App.tui.cards import PlanCard
        session = ScriptSession([delta('Some thoughts, no steps.')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await self.plan_mode(app, pilot)
            await self.send(app, pilot, 'think')
            card = self.transcript(app).query_one(PlanCard)
            self.assertEqual(card.plain, 'y go, in auto   n keep planning')
            await pilot.press('n')
            await pilot.pause(0.2)
            self.assertEqual(len(session.calls), 1)
            self.assertEqual(app.mode, 'plan')
            self.assertEqual(card.plain, '→ kept planning')
            self.assertIs(app.focused, app.screen.query_one('#prompt'))

    async def test_plan_card_does_not_follow_to_a_new_conversation(self):
        from App.tui.screens import HomeScreen
        session = ScriptSession([delta('Some thoughts.')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await self.plan_mode(app, pilot)
            await self.send(app, pilot, 'think')
            self.assertIsNotNone(app.active_card())
            await app.show_home()
            await pilot.pause()
            self.assertIsInstance(app.screen, HomeScreen)
            self.assertIsNone(app.active_card())
            await pilot.press('y')
            await pilot.pause()
            self.assertEqual(app.screen.query_one('#prompt').text, 'y')
            self.assertEqual(app.mode, 'plan')
            self.assertEqual(len(session.calls), 1)

    async def test_interrupted_step_stops_running(self):
        from App.tui.work import ToolGroup
        session = ScriptSession([tool('run_command', {'command': 'npm run dev'})], block=True)
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await pilot.press(*'go')
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: list(self.transcript(app).query(ToolGroup)))
            await pilot.press('escape')
            await self.wait_for(pilot, lambda: session.cancels >= 1)
            await pilot.press('escape')
            await self.wait_for(pilot, lambda: app.turns_finished == 1)
            group = self.transcript(app).query_one(ToolGroup)
            self.assertEqual([line.state for line in group.lines], ['error'])
            self.assertIn('cancelled', group.lines[0].plain)
            self.assertTrue(group.summary_plain.endswith('· 1 stopped'), group.summary_plain)
            await pilot.pause(0.6)
            self.assertIsNone(group._timer)

    async def test_chat_turn_has_no_plan_card(self):
        from App.tui.cards import PlanCard
        session = ScriptSession([delta('ok')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'hi')
            self.assertEqual(len(list(self.transcript(app).query(PlanCard))), 0)

    async def test_context_event_updates_ribbon(self):
        session = ScriptSession([ev('text', kind='context', used=9000, maximum=76800, rate=31)])
        app = self.app(session)
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'hi')
            ribbon = app.screen.query_one('#ribbon')
            self.assertIn('12%', ribbon.plain)
            self.assertIn('qwen3-8b · llama.cpp', ribbon.plain)
            self.assertTrue(ribbon.plain.startswith('New conversation'))
            hints = app.screen.query_one('#hints').plain
            self.assertIn('/ finder', hints)
            self.assertNotIn('esc stop', hints)

    async def test_ribbon_narrow_drops_model(self):
        session = ScriptSession([ev('text', kind='context', used=9000, maximum=76800, rate=31)])
        app = self.app(session)
        async with app.run_test(size=(80, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'hi')
            ribbon = app.screen.query_one('#ribbon').plain
            self.assertIn('12%', ribbon)
            self.assertNotIn('qwen3-8b', ribbon)

    async def test_ribbon_shows_rate_while_generating(self):
        session = ScriptSession([ev('text', kind='context', used=9000, maximum=76800, rate=31), delta('x')],
                                block=True)
        app = self.app(session)
        async with app.run_test(size=(120, 30)) as pilot:
            await pilot.pause()
            await pilot.press(*'go')
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: '31 tok/s' in app.screen.query_one('#ribbon').plain)
            session.release.set()
            await self.wait_for(pilot, lambda: app.turns_finished == 1)
            self.assertNotIn('tok/s', app.screen.query_one('#ribbon').plain)

    async def test_queued_task_event_shows_status(self):
        from App.tui.widgets import StatusNote
        session = ScriptSession([ev('task', status='queued', queued_behind='other'), delta('ok')])
        app = self.app(session)
        toasts = capture_toasts(app)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'hi')
            notes = [n.plain for n in self.transcript(app).query(StatusNote)]
            self.assertIn('Queued behind another request…', notes)
            self.assertIn('Queued behind another request…', toasts)  # Also a toast.

    async def test_esc_while_busy_calls_session_cancel_once(self):
        from App.tui.widgets import StatusNote
        session = ScriptSession([delta('partial')], block=True)
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await pilot.press(*'go')
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: session.calls and app.runner.busy)
            self.assertIn('esc stop', app.screen.query_one('#hints').plain)
            await pilot.press('escape')
            await self.wait_for(pilot, lambda: session.cancels >= 1)
            await pilot.pause(0.05)
            self.assertEqual(session.cancels, 1)
            self.assertTrue(app.runner.busy)
            await pilot.press('escape')  # Second press gives up.
            await self.wait_for(pilot, lambda: app.turns_finished == 1)
            self.assertEqual(session.cancels, 2)
            self.assertIn('Interrupted.', [n.plain for n in self.transcript(app).query(StatusNote)])
            await pilot.press('escape')  # Idle: nothing to cancel.
            await pilot.pause()
            self.assertEqual(session.cancels, 2)

    async def test_tab_cycles_modes_and_plan_sends_read_only(self):
        session = ScriptSession([delta('ok')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await pilot.press('tab')
            self.assertEqual(app.mode, 'auto')
            await self.send(app, pilot, 'a')
            await pilot.press('tab')
            await pilot.pause()
            self.assertEqual(app.mode, 'plan')
            self.assertTrue(app.screen.query_one('#hints').plain.startswith('plan'))
            await self.send(app, pilot, 'b')
            await pilot.press('tab')
            self.assertEqual(app.mode, 'chat')
            await self.send(app, pilot, 'c')
            seen = [(c['text'], c['autonomous'], c['permission']) for c in session.calls]
            self.assertEqual(seen, [('a', True, None), ('b', False, 'read_only'), ('c', False, None)])

    async def test_streaming_is_batched(self):
        from App.tui.widgets import AnswerBlock
        chars = ''.join(itertools.islice(itertools.cycle('abcdefg hij\n'), 2000))
        session = ScriptSession([delta(c) for c in chars])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'long')
            answer = self.transcript(app).query_one(AnswerBlock)
            await answer.settle()
            self.assertLessEqual(answer.updates, 200)
            self.assertEqual(answer.text, chars)
            self.assertEqual(answer.source, chars)

    async def test_answer_with_unicode_renders(self):
        from App.tui.widgets import AnswerBlock
        session = ScriptSession([delta('ação '), delta('✓ 🚀')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'olá ✓')
            answer = self.transcript(app).query_one(AnswerBlock)
            await answer.settle()
            await pilot.pause()
            self.assertEqual(answer.source, 'ação ✓ 🚀')
            self.assertIn('ação', app.export_screenshot())
            self.assertIn('olá', app.screen.query_one('UserMessage').text)

    async def test_initial_prompt_is_sent_once(self):
        from App.tui.chat import ChatScreen
        session = ScriptSession([delta('on it')])
        app = self.app(session, prompt='fix the tests')
        async with app.run_test(size=(100, 30)) as pilot:
            await self.wait_for(pilot, lambda: app.turns_finished == 1)
            self.assertIsInstance(app.screen, ChatScreen)
            self.assertEqual([c['text'] for c in session.calls], ['fix the tests'])

    async def test_deep_next_applies_to_one_message(self):
        session = ScriptSession([delta('ok')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            app.deep_next = True
            await self.send(app, pilot, 'a')
            await self.send(app, pilot, 'b')
            self.assertEqual([c['deep'] for c in session.calls], [True, False])
            self.assertFalse(app.deep_next)

    async def test_failed_turn_shows_error(self):
        from App.tui.widgets import StatusNote
        session = ScriptSession([], result=TurnResult('host said no', 'error'))
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'x')
            notes = [n.plain for n in self.transcript(app).query(StatusNote)]
            self.assertIn('The request failed. host said no', notes)

    async def test_incomplete_turn_names_its_reason(self):
        from App.tui.widgets import StatusNote
        for reason, text in (('failed_changes', 'Finished, but some file changes failed.'),
                             ('plan_pending', 'Finished with plan steps still pending.'),
                             ('cut_short', 'The answer was cut short.')):
            session = ScriptSession([], result=TurnResult('answer', 'incomplete', reason))
            app = self.app(session)
            async with app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                await self.send(app, pilot, 'x')
                notes = [n.plain for n in self.transcript(app).query(StatusNote)]
                self.assertIn(text, notes)

    async def test_a_finished_turn_shows_its_evidence_ledger_not_a_warning(self):
        from App.tui.widgets import StatusNote
        ledger = {'files_changed': ['calc.py'], 'checks': [{'kind': 'tests', 'passed': True, 'tests_run': 3,
                                                            'current': True}],
                  'uncovered': [], 'commands': 0, 'failed_commands': 0, 'failed_changes': 0}
        session = ScriptSession([], result=TurnResult('Fixed.', 'completed', '', ledger))
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'x')
            notes = [n.plain for n in self.transcript(app).query(StatusNote)]
            self.assertIn('1 file changed · tests passed (3) on the current files', notes)


class TurnRunnerTests(unittest.TestCase):
    def test_cancel_answers_a_pending_confirm_with_no(self):
        from App.tui.bridge import ConfirmRequest, TurnFinished, TurnRunner

        class App:
            def __init__(self):
                self.messages = []

            def post_message(self, message):
                self.messages.append(message)
                return True

        session = ScriptSession([ev('confirm', id='c1', name='write_file', args={})])
        app = App()
        runner = TurnRunner(app, session)
        runner.start('x')
        deadline = time.monotonic() + 5
        while not any(isinstance(m, ConfirmRequest) for m in app.messages):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)
        self.assertTrue(runner.busy)
        with self.assertRaises(RuntimeError):
            runner.start('y')  # One turn at a time.
        runner.cancel()
        runner.join(5)
        self.assertTrue(runner.busy)  # The UI thread ends the turn, once it handled TurnFinished.
        self.assertTrue(any(isinstance(m, TurnFinished) for m in app.messages))
        runner.finish()
        self.assertFalse(runner.busy)
        self.assertEqual((session.cancels, session.answers), (1, ['no']))
        self.assertEqual(session.calls[0]['permission'], None)


class LateRegisterSession(ScriptSession):
    """``cancel`` returns False (no turn yet) until ``run_turn`` has registered its turn."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.registered = threading.Event()
        self.go = threading.Event()
        self.false_cancels = 0

    def run_turn(self, text, **kwargs):
        self.go.wait(5)
        self.registered.set()
        return super().run_turn(text, **kwargs)

    def cancel(self):
        if not self.registered.is_set():
            self.false_cancels += 1
            return False
        return super().cancel()


class TurnBoundaryTests(unittest.IsolatedAsyncioTestCase):
    """Review fixes: UI-owned turn boundary, pending cancel, reset/queue/tool pairing."""

    setUp = ChatScreenTests.setUp
    app = ChatScreenTests.app
    wait_for = ChatScreenTests.wait_for
    send = ChatScreenTests.send
    transcript = ChatScreenTests.transcript

    async def test_submit_while_turn_finished_pending_waits_in_order(self):
        from App.tui.widgets import AnswerBlock, UserMessage
        session = ScriptSession([delta('ok')], block=True)
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await pilot.press(*'one')
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: session.calls and app.runner.busy)
            await app.submit('two')  # Queued behind the running turn.
            session.release.set()
            app.runner.join(5)  # Turn thread done; its TurnFinished not handled yet (no await).
            await app.submit('three')
            self.assertEqual(app.queued, ['two', 'three'])
            self.assertEqual(len(session.calls), 1)
            await self.wait_for(pilot, lambda: app.turns_finished == 3)
            self.assertEqual([c['text'] for c in session.calls], ['one', 'two', 'three'])
            transcript = self.transcript(app)
            self.assertEqual([u.text for u in transcript.query(UserMessage)], ['one', 'two', 'three'])
            self.assertEqual([a.text for a in transcript.query(AnswerBlock)], ['ok', 'ok', 'ok'])
            self.assertFalse(app.runner.busy)
            self.assertNotIn('esc stop', app.screen.query_one('#hints').plain)

    async def test_result_text_shows_after_reset_without_deltas(self):
        from App.tui.widgets import AnswerBlock
        session = ScriptSession([delta('draft'), ev('text', kind='reset')],
                                result=TurnResult('final answer', 'completed'))
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'q')
            texts = [a.text for a in self.transcript(app).query(AnswerBlock)]
            self.assertEqual(texts[-1], 'final answer')

    async def test_text_kept_before_tool_calls_stays_and_result_still_shows(self):
        from App.tui.widgets import AnswerBlock
        session = ScriptSession([delta('full answer'), ev('text', kind='keep'), ev('text', kind='reset')],
                                result=TurnResult('summary', 'completed'))
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'q')
            texts = [a.text for a in self.transcript(app).query(AnswerBlock)]
            self.assertEqual(texts[-2:], ['full answer', 'summary'])

    async def test_esc_before_turn_registered_cancels_once_registered(self):
        session = LateRegisterSession([delta('x')], block=True)
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await pilot.press(*'go')
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: app.runner.busy)
            await pilot.press('escape')
            await self.wait_for(pilot, lambda: session.false_cancels >= 1)
            session.go.set()
            await self.wait_for(pilot, lambda: session.cancels >= 1)
            self.assertEqual(session.cancels, 1)
            await pilot.press('escape')
            await self.wait_for(pilot, lambda: app.turns_finished == 1)

    async def test_message_queued_during_screen_switch_gets_note(self):
        from App.tui.widgets import StatusNote
        session = ScriptSession([delta('ok')], block=True)
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await asyncio.gather(app.submit('first'), app.submit('second'))
            await self.wait_for(pilot, lambda: session.calls and app.runner.busy)
            notes = [n.plain for n in self.transcript(app).query(StatusNote)]
            self.assertIn('Queued: second', notes)
            session.release.set()
            await self.wait_for(pilot, lambda: app.turns_finished == 2)
            self.assertEqual([c['text'] for c in session.calls], ['first', 'second'])

    async def test_same_tool_twice_pairs_results_in_order(self):
        from App.tui.widgets import ToolLine
        ok_result = {'result_version': 1, 'ok': True, 'status': 'ok', 'data': {'text': 'x'}, 'error': None}
        failed = {'result_version': 1, 'ok': False, 'status': 'error', 'data': {},
                  'error': {'code': 'error', 'message': 'missing'}}
        session = ScriptSession([
            tool('read_file', {'path': 'a.py'}),
            tool('read_file', {'path': 'b.py'}),
            tool('read_file', ok_result, done=True, status='ok'),
            tool('read_file', failed, done=True, status='error'),
        ])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'q')
            lines = list(self.transcript(app).query(ToolLine))
            self.assertEqual(len(lines), 2)
            self.assertEqual([(l.summary, l.state) for l in lines], [(lines[0].summary, 'ok'),
                                                                     (lines[1].summary, 'error')])
            self.assertIn('a.py', lines[0].summary)
            self.assertIn('b.py', lines[1].summary)


from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
