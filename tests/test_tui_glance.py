"""Glance (ctrl+g): context, changes, running commands and session details in one sheet."""
import time
import unittest

from App.cli import args as cli_args
from tests.test_tui_chat import ScriptSession, delta, ev
from tests.test_tui_home import temp_settings, text_of

SAMPLE = {
    'title': 'Harness follow-ups', 'used': 15400, 'maximum': 32768, 'cached': 88, 'cache_miss': 'tool list changed',
    'changes_count': 2, 'changes': [('modified', 'App/verna_cli.py', 14, 3), ('added', 'tests/test_restart.py', None, None)],
    'services': ['pytest -q · 12s'], 'model': 'QFN', 'backend': 'Strata', 'effort': 'medium', 'permission': 'ask',
    'mode': 'auto', 'skills': ['tdd', 'debugging'], 'engine': 'desktop', 'folder': '…\\Desktop\\Verna:main',
    'version': '2.3',
}


class GlanceColumnTests(unittest.TestCase):
    def test_columns_and_every_value(self):
        from App.tui.glance import glance_columns
        columns = glance_columns(SAMPLE)
        self.assertEqual([title for title, _lines in columns], ['CONTEXT', 'CHANGES  2 files', 'RUNNING', 'SESSION'])
        text = '\n'.join(line for _title, lines in columns for line in lines)
        for expected in ('15,400 of 32,768', '47%', '88% cached last round', 're-read: tool list changed',
                         'M App/verna_cli.py  +14 −3', 'A tests/test_restart.py', 'd diff   u undo',
                         'pytest -q · 12s', 'QFN · Strata', 'effort medium', 'permission ask', 'auto mode',
                         '2 skills on', 'engine desktop', '…\\Desktop\\Verna:main', 'verna 2.3'):
            self.assertIn(expected, text)

    def test_empty_columns(self):
        from App.tui.glance import glance_columns
        columns = dict(glance_columns({'changes_count': 0, 'changes': [], 'services': [], 'skills': []}))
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

    async def test_narrow_glance_stacks_two_by_two(self):
        session = ScriptSession([delta('ok')])
        app = self.app(session)
        async with app.run_test(size=(80, 36)) as pilot:
            await pilot.pause()
            await self.send(app, pilot, 'hi')
            await pilot.press('ctrl+g')
            await pilot.pause()
            self.assertEqual(app.chat.query_one('#glance').styles.grid_size_columns, 2)
            await pilot.resize_terminal(120, 36)
            await pilot.pause()
            self.assertEqual(app.chat.query_one('#glance').styles.grid_size_columns, 4)


if __name__ == '__main__':
    unittest.main()
