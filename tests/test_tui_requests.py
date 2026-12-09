"""Approval cards that arrive while one is open, and crash tracebacks kept in the CLI log."""
import time
import unittest
from unittest import mock

from App.cli import args as cli_args
from tests.test_tui_chat import ScriptSession
from tests.test_tui_home import temp_settings


def fetch(cid, url):
    return {'id': cid, 'name': 'fetch_page', 'args': {'url': url, 'max_chars': 2500}}


class QueuedRequestTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.settings = temp_settings(self)

    def app(self):
        from App.tui.app import VernaApp
        return VernaApp(ScriptSession([]), cli_args.Options())

    async def wait_for(self, pilot, condition, timeout=5.0):
        deadline = time.monotonic() + timeout
        while not condition():
            if time.monotonic() > deadline:
                self.fail('condition not reached')
            await pilot.pause(0.02)

    async def two_cards(self, app, pilot, answers):
        from App.tui.bridge import ConfirmRequest
        for data in (fetch('c1', 'https://a.example'), fetch('c2', 'https://b.example')):
            app.post_message(ConfirmRequest(data, lambda value, cid=data['id']: answers.append((cid, value))))
        await self.wait_for(pilot, lambda: app.active_card() is not None)
        await pilot.pause(0.1)

    async def test_second_card_waits_and_both_get_their_own_answer(self):
        app, answers = self.app(), []
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.two_cards(app, pilot, answers)
            self.assertEqual(app.active_card().request_id, 'c1')  # The first stays open, not replaced.
            await pilot.press('y')
            await self.wait_for(pilot, lambda: getattr(app.active_card(), 'request_id', None) == 'c2')
            await pilot.press('n')
            await self.wait_for(pilot, lambda: len(answers) == 2)
        self.assertEqual(answers, [('c1', 'yes'), ('c2', 'no')])

    async def test_closing_the_open_card_also_answers_the_queued_one(self):
        app, answers = self.app(), []
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.two_cards(app, pilot, answers)
            app.close_request()  # As when the turn ends or is cancelled.
            await pilot.pause(0.2)
            self.assertIsNone(app.active_card())  # The queued card never opens afterwards.
        self.assertEqual(sorted(answers), [('c1', 'no'), ('c2', 'no')])

    async def test_quitting_answers_queued_cards(self):
        app, answers = self.app(), []
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.two_cards(app, pilot, answers)
            app.action_quit_app()
            await pilot.pause()
        self.assertEqual(sorted(answers), [('c1', 'no'), ('c2', 'no')])

    async def test_expired_queued_card_is_answered_and_the_open_one_stays(self):
        from App.tui.bridge import RequestExpired
        app, answers = self.app(), []
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.two_cards(app, pilot, answers)
            app.post_message(RequestExpired('c2'))
            await self.wait_for(pilot, lambda: answers)
            self.assertEqual(answers, [('c2', 'no')])
            self.assertEqual(app.active_card().request_id, 'c1')
            await pilot.press('y')
            await self.wait_for(pilot, lambda: len(answers) == 2)
            await pilot.pause(0.1)
            self.assertIsNone(app.active_card())
        self.assertEqual(answers, [('c2', 'no'), ('c1', 'yes')])


class FocusedCardKeyTests(QueuedRequestTests):
    """A card with keyboard focus (clicked or Tab): Textual awaits ``Widget.handle_key`` for
    every key, and a card that overrode it synchronously crashed the app (bool can't be awaited)."""

    for _name in [n for n in dir(QueuedRequestTests) if n.startswith('test_')]:
        locals()[_name] = None
    del _name

    def test_cards_do_not_override_textuals_handle_key(self):
        from textual.widget import Widget
        from App.tui import cards
        for cls in (cards.Card, cards.ApprovalCard, cards.MenuCard, cards.PlanCard):
            self.assertIs(cls.handle_key, Widget.handle_key, cls.__name__)

    async def test_keys_on_a_focused_card_answer_it_and_then_do_nothing(self):
        from App.tui.bridge import ConfirmRequest
        app, answers = self.app(), []
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            app.post_message(ConfirmRequest(fetch('c1', 'https://a.example'), answers.append))
            await self.wait_for(pilot, lambda: app.active_card() is not None)
            card = app.active_card()
            card.focus()
            await pilot.pause()
            await pilot.press('a')  # Focused and open: answers it.
            await self.wait_for(pilot, lambda: answers)
            card.focus()  # Still focused once answered, as in the crash.
            await pilot.pause()
            for key in ('a', 'y', 'x', 'enter'):
                await pilot.press(key)
            await pilot.pause(0.2)
            self.assertTrue(app.is_running)
        self.assertEqual(answers, ['conversation'])


class CrashLogTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.settings = temp_settings(self)

    def test_log_crash_appends_the_traceback(self):
        from App.tui.app import crash_log_path, log_crash
        try:
            raise ValueError('card exploded')
        except ValueError as exc:
            log_crash(exc)
        text = crash_log_path().read_text(encoding='utf-8')
        self.assertIn('[tui crash]', text)
        self.assertIn('Traceback (most recent call last)', text)
        self.assertIn('ValueError: card exploded', text)
        self.assertEqual(crash_log_path().parent, self.settings.parent / 'cli-logs')

    def test_log_crash_never_raises(self):
        from App.tui.app import log_crash
        with mock.patch('App.tui.app.crash_log_path', side_effect=OSError('read-only')):
            log_crash(RuntimeError('x'))  # No exception escapes.

    async def test_unhandled_app_error_is_logged(self):
        from App.tui.app import VernaApp, crash_log_path
        app = VernaApp(ScriptSession([]), cli_args.Options())

        def boom():
            raise RuntimeError('handler blew up')
        with self.assertRaises(RuntimeError):
            async with app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                app.call_later(boom)
                await pilot.pause(0.2)
        self.assertIn('RuntimeError: handler blew up', crash_log_path().read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
