"""Glance (ctrl+g): context, changes, running commands and session details in one sheet."""
import time
import unittest

from App.cli import args as cli_args
from tests.test_tui_chat import ScriptSession, delta, ev, tool
from tests.test_tui_home import temp_settings, text_of

SAMPLE = {
    'title': 'Harness follow-ups', 'used': 15400, 'maximum': 32768, 'cached': 88, 'cache_miss': 'tool list changed',
    'changes_count': 2, 'changes': [('modified', 'App/verna_cli.py', 14, 3), ('added', 'tests/test_restart.py', None, None)],
    'services': ['pytest -q · 12s'], 'model': 'QFN', 'backend': 'Strata', 'effort': 'medium', 'permission': 'ask',
    'mode': 'auto', 'skills': ['tdd', 'debugging'], 'engine': 'desktop', 'folder': '…\\Desktop\\Verna:main',
    'version': '2.3',
    'plan': [('Read', 'completed'), ('Fix', 'in_progress'), ('Test', None)],
}


class GlanceColumnTests(unittest.TestCase):
    def test_columns_and_every_value(self):
        from App.tui.glance import glance_columns
        columns = glance_columns(SAMPLE)
        self.assertEqual([title for title, _lines in columns],
                         ['PLAN  1/3', 'CONTEXT', 'CHANGES  2 files', 'RUNNING', 'SESSION'])
        self.assertEqual(columns[0][1], ['● Read', '◐ Fix', '○ Test'])
        text = '\n'.join(line for _title, lines in columns for line in lines)
        for expected in ('15,400 of 32,768', '47%', '88% cached last round', 're-read: tool list changed',
                         'M App/verna_cli.py  +14 −3', 'A tests/test_restart.py', 'd diff   u undo',
                         'pytest -q · 12s', 'QFN · Strata', 'effort medium', 'permission ask', 'auto mode',
                         '2 skills on', 'engine desktop', '…\\Desktop\\Verna:main', 'verna 2.3'):
            self.assertIn(expected, text)

    def test_memory_mode_shows_in_the_session_column(self):
        from App.tui.glance import glance_columns
        columns = dict(glance_columns({**SAMPLE, 'memory': 'keyword only'}))
        self.assertIn('memory keyword only', columns['SESSION'])
        self.assertFalse(any(line.startswith('memory') for line in dict(glance_columns(SAMPLE))['SESSION']))

    def test_auto_mode_shows_the_level_the_host_actually_runs_at(self):
        from App.tui.app import shown_permission
        self.assertEqual(shown_permission('ask', 'auto'), 'yolo (auto mode)')
        self.assertEqual(shown_permission(None, 'auto'), 'yolo (auto mode)')
        self.assertEqual(shown_permission('read_only', 'auto'), 'read_only')  # Read-only stays read-only.
        self.assertEqual(shown_permission('ask', 'chat'), 'ask')
        self.assertEqual(shown_permission(None, 'chat'), 'ask')

    def test_empty_columns(self):
        from App.tui.glance import glance_columns
        columns = dict(glance_columns({'changes_count': 0, 'changes': [], 'services': [], 'skills': []}))
        self.assertNotIn('PLAN', ' '.join(columns))  # No plan, no section.
        self.assertEqual(columns['RUNNING'], ['nothing now'])
        self.assertIn('nothing changed', columns['CHANGES  0 files'])
        self.assertIn('no re-reads', columns['CONTEXT'])


class GlanceScreenTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp_settings(self)

    def app(self, session):
        from App.tui.app import VernaApp
        return VernaApp(session, cli_args.Options())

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

    async def test_ctrl_g_opens_esc_closes_ctrl_b_too(self):
        session = ScriptSession([ev('text', kind='context', used=8192, maximum=32768), delta('ok')])
        app = self.app(session)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'hi')
            glance = app.chat.query_one('#glance')
            self.assertFalse(glance.display)
            await pilot.press('ctrl+g')
            await pilot.pause()
            self.assertTrue(glance.display)
            await self.wait_for(pilot, lambda: '8,192 of 32,768' in text_of(glance.query_one('#glance-context')))
            self.assertIn('qwen3-8b', text_of(glance.query_one('#glance-session')))
            self.assertIs(app.focused, app.chat.query_one('#prompt'))
            await pilot.press('escape')
            await pilot.pause()
            self.assertFalse(glance.display)
            await pilot.press('ctrl+b')
            await pilot.pause()
            self.assertTrue(glance.display)
            await pilot.press('ctrl+g')
            await pilot.pause()
            self.assertFalse(glance.display)

    async def test_d_and_u_open_changes_and_undo_while_open(self):
        session = ScriptSession([delta('ok')])
        app = self.app(session)
        calls = []
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'hi')
            app.action_changes = lambda: calls.append('changes')
            app.action_undo = lambda from_queue=False: calls.append('undo')
            await pilot.press('d')  # Closed: just typing.
            await pilot.pause()
            self.assertEqual(calls, [])
            app.chat.query_one('#prompt').clear()
            await pilot.press('ctrl+g', 'd', 'u')
            await pilot.pause()
            self.assertEqual(calls, ['changes', 'undo'])

    async def test_glance_is_a_column_on_the_right(self):
        session = ScriptSession([delta('ok')])
        app = self.app(session)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'hi')
            await pilot.press('ctrl+g')
            await pilot.pause()
            glance, transcript = app.chat.query_one('#glance'), app.chat.query_one('#transcript')
            self.assertEqual(glance.region.right, app.size.width)
            self.assertGreaterEqual(glance.region.x, transcript.region.right)
            self.assertGreater(glance.region.height, 20)  # The whole height beside the conversation.
            wide = glance.region.width
            await pilot.resize_terminal(80, 36)
            await pilot.pause()
            self.assertLess(app.chat.query_one('#glance').region.width, wide)

    async def test_a_plan_opens_glance_and_lists_its_steps(self):
        plan = {'plan': [{'step': 'Read', 'status': 'completed'}, {'step': 'Fix', 'status': 'in_progress'}]}
        session = ScriptSession([tool('update_plan', plan), delta('working')], block=True)
        app = self.app(session)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await pilot.press(*'go', 'enter')
            await self.wait_for(pilot, lambda: app.chat is not None and app.chat.query_one('#glance').display)
            plan_text = text_of(app.chat.query_one('#glance-plan'))
            self.assertIn('PLAN  1/2', plan_text)
            self.assertIn('◐ Fix', plan_text)
            self.assertEqual(len(list(app.chat.query('#plan-strip'))), 0)  # No one-line strip any more.
            session.release.set()
            await self.wait_for(pilot, lambda: app.turns_finished == 1)

    async def test_a_closed_glance_stays_closed_for_the_next_plan(self):
        plan = {'plan': [{'step': 'Read', 'status': 'in_progress'}]}
        session = ScriptSession([tool('update_plan', plan), delta('ok')])
        app = self.app(session)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'one')
            self.assertTrue(app.chat.query_one('#glance').display)
            await pilot.press('ctrl+g')
            await pilot.pause()
            await self.send(app, pilot, 'two')
            self.assertFalse(app.chat.query_one('#glance').display)

    async def test_a_plan_does_not_open_glance_on_a_narrow_terminal(self):
        plan = {'plan': [{'step': 'Read', 'status': 'in_progress'}]}
        session = ScriptSession([tool('update_plan', plan), delta('ok')])
        app = self.app(session)
        async with app.run_test(size=(80, 36)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'one')
            self.assertFalse(app.chat.query_one('#glance').display)
            await pilot.press('ctrl+g')
            await pilot.pause()
            self.assertIn('Read', text_of(app.chat.query_one('#glance-plan')))

if __name__ == '__main__':
    unittest.main()
