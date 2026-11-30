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

    async def test_home_shows_logo_input_hints_and_footer(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await self.settle(app, pilot)
            screen = app.screen
            self.assertGreaterEqual(len(text_of(screen.query_one('#logo')).splitlines()), 5)
            self.assertIn('ctrl+p commands', text_of(screen.query_one('#hints')))
            self.assertEqual(text_of(screen.query_one('#hints')), 'tab modes   ctrl+p commands')
            self.assertIn('engine: desktop', text_of(screen.query_one('#footer-right')))
            self.assertTrue(text_of(screen.query_one('#footer-right')).startswith('verna '))
            self.assertTrue(text_of(screen.query_one('#mode-line')).startswith('Chat · '))
            prompt = screen.query_one('#prompt')
            self.assertIn('Ask anything', str(prompt.placeholder))
            self.assertIs(app.focused, prompt)
            self.assertIn('Tip', text_of(screen.query_one('#tip')))
            self.assertEqual((app.mode, app.deep_next), ('chat', False))

    async def test_mode_line_shows_model_and_backend(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await self.settle(app, pilot)
            self.assertEqual(text_of(app.screen.query_one('#mode-line')), 'Chat · qwen3-8b · llama.cpp')
        strata = FakeSession(state={'model': 'Fast preset', 'backend': 'strata'})
        app = self.app(strata)
        async with app.run_test(size=(120, 40)) as pilot:
            await self.settle(app, pilot)
            self.assertEqual(text_of(app.screen.query_one('#mode-line')), 'Chat · Fast preset · Strata')

    async def test_tab_cycles_modes(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await self.settle(app, pilot)
            seen = []
            for _ in range(3):
                await pilot.press('tab')
                await pilot.pause()
                seen.append((app.mode, text_of(app.screen.query_one('#mode-line')).split(' · ')[0]))
            self.assertEqual(seen, [('auto', 'Auto'), ('plan', 'Plan'), ('chat', 'Chat')])
            self.assertIs(app.focused, app.screen.query_one('#prompt'))
        app = self.app(autonomous=True)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            self.assertEqual(app.mode, 'auto')

    async def test_home_input_bar_follows_the_mode(self):
        from textual.color import Color
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await self.settle(app, pilot)
            panel = app.screen.query_one('#input-panel')
            variables = app.theme_variables
            seen = []
            for _ in range(4):
                mode = app.mode
                self.assertEqual([c for c in ('-chat', '-auto', '-plan') if panel.has_class(c)], ['-' + mode])
                self.assertEqual(panel.styles.border_left[1], Color.parse(variables['mode-' + mode]))
                line = app.screen.query_one('#mode-line').content
                self.assertIn(variables['mode-' + mode].lower(), str(line.spans[0].style).lower())
                seen.append(mode)
                await pilot.press('tab')
                await pilot.pause()
            self.assertEqual(seen, ['chat', 'auto', 'plan', 'chat'])
            app.theme = 'verna-light'  # A theme change keeps the bar in the mode's colour.
            await pilot.pause()
            self.assertEqual(panel.styles.border_left[1], Color.parse(app.theme_variables['mode-' + app.mode]))

    async def test_accent_is_white_in_verna_dark(self):
        from App.tui.app import THEMES
        dark, light, contrast = THEMES['verna-dark'], THEMES['verna-light'], THEMES['verna-contrast']
        white = '#f2f4f8'
        self.assertEqual((dark.primary, dark.accent), (white, white))
        self.assertEqual((dark.variables['verna-na'], dark.variables['mode-chat']), (white, white))
        self.assertEqual((contrast.primary, contrast.variables['verna-na'], contrast.variables['mode-chat']),
                         ('#ffffff', '#ffffff', '#ffffff'))
        self.assertEqual((light.primary, light.variables['verna-na'], light.variables['mode-chat']),
                         ('#1f2330', '#1f2330', '#1f2330'))
        # Auto and Plan keep their colours.
        self.assertEqual((dark.variables['mode-auto'], dark.variables['mode-plan']), ('#9ece6a', '#7aa2f7'))
        self.assertEqual((light.variables['mode-auto'], light.variables['mode-plan']), ('#3d7a1f', '#2f5bb7'))
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await self.settle(app, pilot)
            self.assertEqual(app.theme, 'verna-dark')
            for name in ('verna-na', 'mode-chat', 'primary', 'accent'):
                self.assertEqual(app.theme_variables[name].lower(), white, name)
            logo = app.screen.query_one('#logo').content
            self.assertTrue(any(white in str(span.style).lower() for span in logo.spans))
            self.assertFalse(any('f2a65a' in str(span.style).lower() for span in logo.spans))
            tip = app.screen.query_one('#tip').content
            self.assertIn(white, str(tip.spans[0].style).lower())

    async def test_small_terminal_uses_compact_wordmark(self):
        app = self.app()
        async with app.run_test(size=(58, 20)) as pilot:
            await pilot.pause()
            self.assertEqual(text_of(app.screen.query_one('#logo')), 'V E R N A')
            await pilot.resize_terminal(120, 40)
            await pilot.pause()
            self.assertGreaterEqual(len(text_of(app.screen.query_one('#logo')).splitlines()), 5)

    async def test_home_renders_unicode_folder(self):
        folder = 'C:\\Área\\proj ✓'
        app = self.app(FakeSession(folder=folder))
        async with app.run_test(size=(120, 40)) as pilot:
            await self.settle(app, pilot)
            self.assertIn(folder, text_of(app.screen.query_one('#footer-left')))

    async def test_footer_shows_git_branch_and_owner(self):
        with patch('App.tui.screens.git_branch', return_value='verna-tui'):
            app = self.app(FakeSession(folder=r'C:\work\verna', owner='cli'))
            app.session.connection.owned = (object(), object())
            async with app.run_test(size=(120, 40)) as pilot:
                await self.settle(app, pilot)
                self.assertEqual(text_of(app.screen.query_one('#footer-left')), r'C:\work\verna:verna-tui')
                self.assertIn('engine: this terminal', text_of(app.screen.query_one('#footer-right')))

    async def test_tip_rotates(self):
        from App.tui import screens
        self.assertGreaterEqual(len(screens.TIPS), 6)
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            first = text_of(app.screen.query_one('#tip'))
            app.screen.next_tip()
            await pilot.pause()
            self.assertNotEqual(text_of(app.screen.query_one('#tip')), first)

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


class LogoTests(unittest.TestCase):
    def test_logo_lines_dimensions(self):
        from App.tui.logo import logo_lines
        lines = logo_lines(120, 40)
        self.assertGreaterEqual(len(lines), 5)
        self.assertEqual(len({len(line) for line in lines}), 1)
        self.assertLessEqual(max(len(line) for line in lines), 60)
        self.assertTrue(any('█' in line for line in lines))
        self.assertEqual(logo_lines(64, 20), lines)
        self.assertEqual(logo_lines(63, 40), ['V E R N A'])
        self.assertEqual(logo_lines(120, 19), ['V E R N A'])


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
