"""Home screen of the full-screen terminal app (Textual), driven headlessly with Pilot."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from App.cli import args as cli_args


class FakeConnection:
    def __init__(self, owner='desktop', owned=None):
        self.owner = owner
        self.owned = owned
        self.closed = False

    def close(self):
        self.closed = True


class FakeClient:
    def __init__(self, state=None):
        self.conversation_id = None
        self.state_data = state if state is not None else {
            'model': r'C:\models\qwen3-8b.gguf', 'backend': 'llamacpp', 'loaded': True, 'context': 32768}
        self.state_calls = 0

    def state(self):
        self.state_calls += 1
        return self.state_data


class FakeSession:
    """The parts of App.cli.session.Session the home screen touches."""

    def __init__(self, folder=r'C:\proj', owner='desktop', state=None):
        self.client = FakeClient(state)
        self.connection = FakeConnection(owner)
        self.folder = folder
        self.conversation_id = None
        self.permission = 'ask'
        self.effort = None
        self.deep_next = False
        self.lost = False
        self.closed = False
        self.cancels = 0

    def cancel(self):
        self.cancels += 1
        return False

    def close(self):
        self.closed = True

    def take_idle_events(self):
        return []


def temp_settings(test) -> Path:
    """Point the app's settings file (theme) at a temp folder for ``test``: never the user's."""
    folder = tempfile.TemporaryDirectory()
    test.addCleanup(folder.cleanup)
    path = Path(folder.name) / 'cli-tui.json'
    patcher = patch('App.tui.app.settings_path', return_value=path)
    patcher.start()
    test.addCleanup(patcher.stop)
    from App.tui import glyphs  # run_tui may pick ASCII for the test console: never leak it.
    glyphs.use_ascii(False)
    test.addCleanup(glyphs.use_ascii, False)
    return path


def text_of(widget) -> str:
    content = widget.content
    return content.plain if hasattr(content, 'plain') else str(content)


class HomeScreenTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.settings = temp_settings(self)

    def test_settings_file_is_a_temp_file(self):
        from App.tui import app as app_module
        self.assertEqual(app_module.settings_path(), self.settings)
        app_module.save_settings(theme='verna-light')
        self.assertEqual(json.loads(self.settings.read_text(encoding='utf-8')), {'theme': 'verna-light'})

    def app(self, session=None, **options):
        from App.tui.app import VernaApp
        return VernaApp(session or FakeSession(), cli_args.Options(**options))

    async def settle(self, app, pilot):
        await pilot.pause()
        await app.workers.wait_for_complete()
        deadline = time.monotonic() + 5
        while app.background_busy() and time.monotonic() < deadline:  # Host calls on daemon threads.
            await pilot.pause(0.02)
        await pilot.pause()

    async def test_home_shows_greeting_input_hints_and_footer(self):
        from App.tui.greetings import GREETINGS
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await self.settle(app, pilot)
            screen = app.screen
            self.assertIn(text_of(screen.query_one('#greeting')), GREETINGS)
            self.assertTrue(text_of(screen.query_one('#home-top')).startswith('◆ verna'))
            self.assertEqual(screen.query_one('#hints').plain, 'chat  tab to switch   @ file   ! shell   / command')
            self.assertIn('qwen3-8b · llama.cpp', text_of(screen.query_one('#home-top')))
            self.assertEqual(text_of(screen.query_one('#footer-right')), 'f1 keys')  # No conversations here.
            self.assertFalse(screen.query_one('#recent').display)
            prompt = screen.query_one('#prompt')
            self.assertEqual(str(prompt.placeholder), 'What are we doing?')
            self.assertIs(app.focused, prompt)
            self.assertEqual(len(list(screen.query('#logo'))) + len(list(screen.query('#tip'))), 0)
            self.assertEqual((app.mode, app.deep_next), ('chat', False))

    async def test_home_top_shows_model_and_backend(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await self.settle(app, pilot)
            self.assertTrue(text_of(app.screen.query_one('#home-top')).endswith('qwen3-8b · llama.cpp'))
        strata = FakeSession(state={'model': 'Fast preset', 'backend': 'strata'})
        app = self.app(strata)
        async with app.run_test(size=(120, 40)) as pilot:
            await self.settle(app, pilot)
            self.assertTrue(text_of(app.screen.query_one('#home-top')).endswith('Fast preset · Strata'))

    async def test_tab_cycles_modes(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await self.settle(app, pilot)
            seen = []
            for _ in range(3):
                await pilot.press('tab')
                await pilot.pause()
                seen.append((app.mode, app.screen.query_one('#hints').plain.split()[0]))
            self.assertEqual(seen, [('auto', 'auto'), ('plan', 'plan'), ('chat', 'chat')])
            self.assertIs(app.focused, app.screen.query_one('#prompt'))
        app = self.app(autonomous=True)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            self.assertEqual(app.mode, 'auto')

    async def test_home_sigil_follows_the_mode(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await self.settle(app, pilot)
            sigil = app.screen.query_one('#sigil')
            seen = []
            for _ in range(4):
                mode = app.mode
                variables = app.theme_variables
                self.assertEqual(text_of(sigil), {'chat': '›', 'auto': '»', 'plan': '◇'}[mode])
                self.assertIn(variables['mode-' + mode].lower(), str(sigil.content.spans[0].style).lower())
                seen.append(mode)
                await pilot.press('tab')
                await pilot.pause()
            self.assertEqual(seen, ['chat', 'auto', 'plan', 'chat'])
            app.theme = 'verna-light'  # A theme change keeps the sigil in the mode's colour.
            await pilot.pause()
            self.assertIn(app.theme_variables['mode-' + app.mode].lower(), str(sigil.content.spans[0].style).lower())

    async def test_running_app_uses_grafite_accent(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await self.settle(app, pilot)
            self.assertEqual(app.theme, 'verna-dark')
            for name in ('mode-chat', 'primary', 'accent'):
                self.assertEqual(app.theme_variables[name].lower(), '#acbafa', name)

    async def test_home_renders_unicode_folder(self):
        folder = 'C:\\Área\\proj ✓'
        app = self.app(FakeSession(folder=folder))
        async with app.run_test(size=(120, 40)) as pilot:
            await self.settle(app, pilot)
            self.assertIn(folder, text_of(app.screen.query_one('#footer-left')))

    async def test_footer_shows_git_branch_and_clean_mark(self):
        folder = 'C:/work/verna'
        with patch('App.tui.screens.git_branch', return_value='verna-tui'), \
                patch('App.tui.screens.git_clean', return_value=True):
            app = self.app(FakeSession(folder=folder))
            async with app.run_test(size=(120, 40)) as pilot:
                await self.settle(app, pilot)
                await pilot.pause(0.2)
                self.assertEqual(text_of(app.screen.query_one('#footer-left')), folder + '  verna-tui ✓')
        with patch('App.tui.screens.git_branch', return_value='main'), \
                patch('App.tui.screens.git_clean', return_value=False):
            app = self.app(FakeSession(folder=folder))
            async with app.run_test(size=(120, 40)) as pilot:
                await self.settle(app, pilot)
                await pilot.pause(0.2)
                self.assertEqual(text_of(app.screen.query_one('#footer-left')), folder + '  main')

    def test_recent_rows_and_greeting(self):
        import random
        from App.tui.greetings import GREETINGS, pick_greeting
        from App.tui.screens import recent_rows
        convs = [{'id': n, 'titulo': f'Chat {n}', 'atualizado_em': 1_700_000_000, 'mensagens': 12} for n in range(4)]
        rows = recent_rows(convs)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0][:2], ('0', 'Chat 0'))
        self.assertTrue(rows[0][2].endswith(' · 12 messages'), rows[0][2])
        self.assertEqual(recent_rows([{'id': 5, 'title': 'T'}])[0][2].count('messages'), 0)
        self.assertGreaterEqual(len(GREETINGS), 15)
        self.assertIn(pick_greeting(random.Random(1)), GREETINGS)

    async def test_home_lists_recent_conversations_and_numbers_resume(self):
        from tests.test_tui_palette import rich_session
        session = rich_session('C:/proj')
        app = self.app(session)
        async with app.run_test(size=(120, 40)) as pilot:
            await self.settle(app, pilot)
            recent = app.screen.query_one('#recent')
            deadline = time.monotonic() + 5
            while 'Write docs' not in text_of(recent) and time.monotonic() < deadline:
                await pilot.pause(0.05)
            self.assertTrue(recent.display)
            self.assertIn('pick up where you left off', text_of(recent))
            self.assertIn('1  Fix the tests', text_of(recent))
            self.assertIn('2  Write docs', text_of(recent))
            self.assertEqual(text_of(app.screen.query_one('#footer-right')), '1–2 resume   f1 keys')
            await pilot.press('x', '2')  # Text in the box: digits are typing.
            await pilot.pause()
            self.assertEqual(app.screen.query_one('#prompt').text, 'x2')
            app.screen.query_one('#prompt').clear()
            await pilot.press('2')
            deadline = time.monotonic() + 5
            while session.conversation_id != 9 and time.monotonic() < deadline:
                await pilot.pause(0.05)
            self.assertEqual(session.conversation_id, 9)

    async def test_ctrl_d_quits_with_code_zero(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.press('ctrl+d')
            await pilot.pause()
        self.assertEqual(app.return_code, 0)

    async def test_restart_command_leaves_with_the_restart_code(self):
        import App.tui
        from App.tui.app import MUTATING
        self.assertIn('restart', MUTATING)  # It waits for a running turn, as /model does.
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await self.settle(app, pilot)
            await pilot.press(*'/restart')
            await pilot.press('enter')
            await pilot.pause()
        self.assertEqual(app.return_code, App.tui.RESTART_EXIT_CODE)
        self.assertTrue(app._quitting)

    async def test_engine_prints_go_to_engine_log(self):
        import io
        from App.tui.app import VernaApp
        log = io.StringIO()
        app = VernaApp(FakeSession(), cli_args.Options(), engine_log=log)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            print('[tool protocol] engine diagnostics')
            await pilot.pause()
            await pilot.pause()
        self.assertIn('[tool protocol] engine diagnostics', log.getvalue())


class RunTuiTests(unittest.TestCase):
    def test_run_tui_returns_app_exit_code(self):
        import App.tui
        from App.tui import app as app_module
        seen = {}

        def fake_run(self, *a, **kw):
            seen['app'] = self
            self._return_code = 3
            return 'ignored result value'

        with patch.object(app_module.VernaApp, 'run', fake_run):
            code = App.tui.run_tui(FakeSession(), cli_args.Options(), connect='C', session_factory='F')
        self.assertEqual(code, 3)
        self.assertEqual((seen['app'].connect, seen['app'].session_factory), ('C', 'F'))
        with patch.object(app_module.VernaApp, 'run', lambda self, *a, **kw: None):
            self.assertEqual(App.tui.run_tui(FakeSession(), cli_args.Options()), 0)


from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
