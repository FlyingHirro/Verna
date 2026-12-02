"""The finder: one sheet above the prompt for commands (/), files (@) and conversations (#)."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from App.cli import args as cli_args
from tests.test_tui_palette import rich_session

COMMANDS = [('model', '[name|unload]', 'Switch the model'), ('mode', '', 'Chat, auto or plan'),
            ('status', '', 'Engine, model, context')]
CONVS = [{'id': 7, 'titulo': 'Fix the tests', 'atualizado_em': 1_700_000_000},
         {'id': 9, 'titulo': 'Model picker shows the backend', 'atualizado_em': 1_700_000_500}]


class FinderLogicTests(unittest.TestCase):
    def test_trigger(self):
        from App.tui import finder
        self.assertEqual(finder.trigger('/mo', (0, 3)), ('all', 'mo'))
        self.assertEqual(finder.trigger('  /st', (0, 5)), ('all', 'st'))
        self.assertIsNone(finder.trigger('/model qfn', (0, 10)))
        self.assertEqual(finder.trigger('#harn', (0, 5)), ('conversations', 'harn'))
        self.assertEqual(finder.trigger('look at @mod', (0, 12)), ('files', 'mod'))
        self.assertEqual(finder.trigger('look at @', (0, 9)), ('files', ''))
        self.assertIsNone(finder.trigger('mail me@home', (0, 12)))
        self.assertIsNone(finder.trigger('plain text', (0, 10)))

    def test_results_grouping(self):
        from App.tui import finder
        groups = finder.results('all', 'mo', COMMANDS, ['App/tui/modals.py', 'README.md'], CONVS)
        self.assertEqual([name for name, _items in groups], ['commands', 'files', 'conversations'])
        self.assertEqual([i.name for i in groups[0][1]], ['model', 'mode'])
        self.assertEqual(groups[1][1][0].value, 'App/tui/modals.py')
        self.assertEqual(groups[2][1][0].value, '9')

    def test_empty_slash_lists_only_commands(self):
        from App.tui import finder
        groups = finder.results('all', '', COMMANDS, ['a.py'], CONVS)
        self.assertEqual([name for name, _items in groups], ['commands'])

    def test_scoped_results(self):
        from App.tui import finder
        self.assertEqual([n for n, _ in finder.results('files', 'read', COMMANDS, ['README.md'], CONVS)], ['files'])
        convs = finder.results('conversations', '', COMMANDS, [], CONVS)
        self.assertEqual([i.value for i in convs[0][1]], ['7', '9'])


class FinderScreenTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.folder = self.dir.name
        patcher = mock.patch('App.tui.app.settings_path', return_value=Path(self.folder) / 'cli-tui.json')
        patcher.start()
        self.addCleanup(patcher.stop)
        from App.tui import glyphs
        glyphs.use_ascii(False)
        root = Path(self.folder)
        for rel in ('src/app.py', 'src/util.py', 'README.md'):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text('x', encoding='utf-8')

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

    def finder(self, app):
        return app.screen.query_one('#finder')

    def prompt(self, app):
        return app.screen.query_one('#prompt')

    async def test_ctrl_p_prefills_slash(self):
        app = self.app(rich_session(self.folder))
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await pilot.press('ctrl+p')
            await pilot.pause()
            self.assertEqual(self.prompt(app).text, '/')
            self.assertTrue(self.finder(app).visible)

    async def test_ctrl_l_lists_conversations_and_enter_opens_one(self):
        session = rich_session(self.folder)
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await pilot.press('ctrl+l')
            await self.wait_for(pilot, lambda: self.finder(app).visible)
            self.assertEqual(self.prompt(app).text, '#')
            self.assertIn('Fix the tests', self.finder(app).plain)
            await pilot.press(*'fix')
            await pilot.pause()
            self.assertEqual([c.value for c in self.finder(app).candidates], ['7'])
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: session.conversation_id == 7)
            self.assertIn(('conversation', 'open', {'conversation_id': 7}), session.client.calls)

    async def test_at_word_completes_a_file(self):
        app = self.app(rich_session(self.folder))
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await pilot.press(*'look at @util')
            await self.wait_for(pilot, lambda: self.finder(app).visible and self.finder(app).candidates
                                and self.finder(app).candidates[0].value == 'src/util.py')
            await pilot.press('enter')
            await pilot.pause()
            self.assertEqual(self.prompt(app).text, 'look at @src/util.py ')
            self.assertFalse(self.finder(app).visible)

    async def test_escape_closes_and_keeps_the_text(self):
        app = self.app(rich_session(self.folder))
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await pilot.press(*'look at @')
            await self.wait_for(pilot, lambda: self.finder(app).visible)
            await pilot.press('escape')
            await pilot.pause()
            self.assertFalse(self.finder(app).visible)
            self.assertEqual(self.prompt(app).text, 'look at @')

    async def test_slash_finds_files_and_conversations_too(self):
        app = self.app(rich_session(self.folder))
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await pilot.press(*'/util')
            await self.wait_for(pilot, lambda: '@ src/util.py' in self.finder(app).plain)
            self.prompt(app).clear()
            await pilot.press(*'/do')  # /undo and 'Write docs': two groups, labelled.
            await self.wait_for(pilot, lambda: '# Write docs' in self.finder(app).plain)
            self.assertIn('/undo', self.finder(app).plain)
            self.assertIn('conversations', self.finder(app).plain)

    async def test_finder_while_scanning(self):
        release = threading.Event()
        from App.tui import pickers

        def slow_list(folder, *args, **kwargs):
            release.wait(5)
            return ['src/util.py']

        app = self.app(rich_session(self.folder))
        with mock.patch.object(pickers, 'list_files', slow_list):
            async with app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                await pilot.press(*'@ut')
                await self.wait_for(pilot, lambda: 'scanning' in self.finder(app).plain)
                await pilot.press(*'i')  # Typing never waits for the scan.
                await pilot.pause()
                self.assertEqual(self.prompt(app).text, '@uti')
                release.set()
                await self.wait_for(pilot, lambda: 'src/util.py' in self.finder(app).plain)

    async def test_escape_during_a_turn_closes_only_the_finder(self):
        from tests.test_tui_chat import delta
        session = rich_session(self.folder, [delta('working')], block=True)
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await pilot.press(*'go')
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: app.runner.busy and app.chat is not None and app.screen is app.chat)
            await pilot.press(*'/he')
            await self.wait_for(pilot, lambda: self.finder(app).visible)
            await pilot.press('escape')
            await pilot.pause(0.2)
            self.assertFalse(self.finder(app).visible)
            self.assertEqual(session.cancels, 0)
            self.assertEqual(self.prompt(app).text, '/he')
            session.release.set()
            session.cancels = 2

    async def pick_file(self, app, pilot, value):
        finder = self.finder(app)
        await self.wait_for(pilot, lambda: any(c.value == value for c in finder.candidates))
        while finder.chosen().value != value:
            await pilot.press('down')
        await pilot.press('enter')
        await pilot.pause()

    async def test_a_file_picked_from_a_slash_search_is_attached(self):
        app = self.app(rich_session(self.folder))
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await pilot.press(*'see @app')  # An earlier '@' query must not leak into the next pick.
            await self.wait_for(pilot, lambda: self.finder(app).visible and self.finder(app).candidates)
            self.prompt(app).clear()
            await pilot.press(*'/util')
            await self.pick_file(app, pilot, 'src/util.py')
            self.assertEqual(self.prompt(app).text, '@src/util.py ')

    async def test_files_made_during_a_turn_show_up_after_it(self):
        from tests.test_tui_chat import delta
        session = rich_session(self.folder, [delta('ok')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await pilot.press(*'@uti')
            await self.wait_for(pilot, lambda: self.finder(app).candidates)
            self.prompt(app).clear()
            (Path(self.folder) / 'src' / 'new_module.py').write_text('x', encoding='utf-8')
            done = app.turns_finished
            await pilot.press(*'hi', 'enter')
            await self.wait_for(pilot, lambda: app.turns_finished > done)
            await pilot.press(*'@new')
            await self.wait_for(pilot, lambda: any(c.value == 'src/new_module.py' for c in self.finder(app).candidates))

    async def test_bare_resume_opens_the_finder_on_conversations(self):
        app = self.app(rich_session(self.folder), resume=True)
        async with app.run_test(size=(100, 30)) as pilot:
            await self.wait_for(pilot, lambda: self.prompt(app).text == '#' and self.finder(app).visible)


if __name__ == '__main__':
    unittest.main()
