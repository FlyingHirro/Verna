"""The Continue control: a stopped, cut-short or failed turn offers it (click, ctrl+r, /continue),
and using it sends "Continue" as the next message, the same way typing it does."""
import time
import unittest

from App.cli import args as cli_args
from App.cli.session_types import TurnResult
from tests.test_tui_chat import ScriptSession, delta
from tests.test_tui_home import temp_settings


class ContinueTests(unittest.IsolatedAsyncioTestCase):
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

    @staticmethod
    def offers(app) -> list:
        from App.tui.widgets import ContinueOffer
        return list(app.chat.transcript.query(ContinueOffer))

    @staticmethod
    def hints(app) -> str:
        return app.screen.query_one('#hints').plain

    @staticmethod
    def user_texts(app) -> list:
        from App.tui.widgets import UserMessage
        return [u.text for u in app.chat.transcript.query(UserMessage)]

    async def test_a_cancelled_turn_offers_continue_and_a_completed_one_does_not(self):
        session = ScriptSession([delta('ok')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'hi')
            self.assertEqual(self.offers(app), [])
            self.assertNotIn('ctrl+r', self.hints(app))
            session.result = TurnResult('partial', 'cancelled')
            await self.send(app, pilot, 'again')
            offers = self.offers(app)
            self.assertEqual(len(offers), 1)
            self.assertIn('Continue', offers[0].plain)
            self.assertIn('ctrl+r', offers[0].plain)
            self.assertIn('ctrl+r continue', self.hints(app))

    async def test_every_cut_short_status_offers_it(self):
        for status in ('cancelled', 'interrupted', 'incomplete', 'error'):
            session = ScriptSession([], result=TurnResult('partial', status, 'cut_short'))
            app = self.app(session)
            async with app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                await self.send(app, pilot, 'x')
                self.assertEqual(len(self.offers(app)), 1, status)

    async def test_interrupted_note_points_at_the_key(self):
        from App.tui.widgets import StatusNote
        session = ScriptSession([], result=TurnResult('', 'interrupted'))
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'x')
            notes = [n.plain for n in app.chat.transcript.query(StatusNote)]
            self.assertIn('The engine stopped mid-task. Continue (ctrl+r) resumes from the saved progress.', notes)

    async def test_clicking_it_sends_continue_like_typing_it(self):
        session = ScriptSession([delta('partial')], result=TurnResult('partial', 'cancelled'))
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'write the report')
            session.result = TurnResult('rest of it', 'completed')
            done = app.turns_finished
            self.assertTrue(await pilot.click(self.offers(app)[0]))
            await self.wait_for(pilot, lambda: app.turns_finished > done)
            self.assertEqual([c['text'] for c in session.calls], ['write the report', 'Continue'])
            self.assertEqual(self.user_texts(app), ['write the report', 'Continue'])
            self.assertEqual(self.offers(app), [])  # A normal finish: no offer.
            self.assertNotIn('ctrl+r', self.hints(app))

    async def test_ctrl_r_sends_continue_once(self):
        session = ScriptSession([], result=TurnResult('partial', 'cancelled'))
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'go')
            session.result = TurnResult('done', 'completed')
            done = app.turns_finished
            await pilot.press('ctrl+r', 'ctrl+r')  # The second press finds no offer.
            await self.wait_for(pilot, lambda: app.turns_finished > done)
            await pilot.pause(0.1)
            self.assertEqual([c['text'] for c in session.calls], ['go', 'Continue'])
            await pilot.press('ctrl+r')  # No offer after a completed turn: nothing is sent.
            await pilot.pause(0.1)
            self.assertEqual(len(session.calls), 2)
            self.assertEqual(app.chat.query_one('#prompt').text, '')

    async def test_a_new_turn_takes_it_away_and_it_is_ignored_while_busy(self):
        session = ScriptSession([], result=TurnResult('partial', 'cancelled'))
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'first')
            self.assertEqual(len(self.offers(app)), 1)
            session.result = TurnResult('ok', 'completed')
            session.block = True
            await pilot.press(*'second')
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: app.runner.busy and len(session.calls) == 2)
            self.assertEqual(self.offers(app), [])  # Gone as soon as the turn started.
            self.assertNotIn('ctrl+r', self.hints(app))
            app.chat.offer_continue()  # Even with one standing, a running turn ignores it.
            await pilot.pause()
            await pilot.press('ctrl+r')
            await pilot.click(self.offers(app)[0])
            await pilot.pause(0.1)
            self.assertFalse(app.continue_answer())
            self.assertEqual(len(session.calls), 2)
            self.assertEqual(app.queued, [])
            self.assertEqual(len(self.offers(app)), 1)
            session.release.set()
            await self.wait_for(pilot, lambda: app.turns_finished == 2)
            self.assertEqual(self.offers(app), [])  # Completed: the stray offer went too.

    async def test_only_the_newest_stopped_turn_keeps_one(self):
        session = ScriptSession([], result=TurnResult('partial', 'cancelled'))
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'one')
            old = self.offers(app)[0]
            await self.send(app, pilot, 'two')
            offers = self.offers(app)
            self.assertEqual(len(offers), 1)
            self.assertIsNot(offers[0], old)
            self.assertFalse(old.is_attached)

    async def test_another_conversation_has_no_offer(self):
        session = ScriptSession([], result=TurnResult('partial', 'cancelled'))
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'one')
            self.assertEqual(len(self.offers(app)), 1)
            await app.show_conversation([{'role': 'user', 'content': 'old'},
                                         {'role': 'assistant', 'content': 'answer'}])
            await pilot.pause()
            self.assertEqual(self.offers(app), [])
            self.assertFalse(app.chat.continue_offered)
            self.assertNotIn('ctrl+r', self.hints(app))
            await pilot.press('ctrl+r')
            await pilot.pause(0.1)
            self.assertEqual(len(session.calls), 1)

    async def test_slash_continue_sends_it(self):
        session = ScriptSession([], result=TurnResult('partial', 'cancelled'))
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'go')
            session.result = TurnResult('done', 'completed')
            await self.send(app, pilot, '/continue')
            self.assertEqual([c['text'] for c in session.calls], ['go', 'Continue'])
            self.assertEqual(self.offers(app), [])


class ContinueHintTests(unittest.TestCase):
    def test_idle_keys_lead_with_continue(self):
        from App.tui import bars
        self.assertEqual(bars.hint_parts('chat', 'idle', 'chat', [('ctrl+r', 'continue')])[2],
                         'ctrl+r continue   / finder   ctrl+g glance')

    def test_ctrl_r_is_bound_once(self):
        from App.tui.app import VernaApp
        from App.tui.chat import ChatScreen
        from textual.widgets import TextArea
        keys = [key for cls in (VernaApp, ChatScreen, TextArea) for b in cls.BINDINGS
                for key in b.key.split(',')]
        self.assertEqual(keys.count('ctrl+r'), 1)


if __name__ == '__main__':
    unittest.main()
