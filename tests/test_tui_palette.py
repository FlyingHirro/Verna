"""Command palette, slash commands, pickers, sessions, skills, files, copy/export, themes,
side panel, lifecycle and reconnect of the full-screen app."""
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from App.cli import args as cli_args
from App.cli import commands
from App.cli.session_types import TurnResult
from tests.test_tui_chat import ScriptSession, capture_toasts, delta, ev
from tests.test_tui_home import FakeClient, FakeConnection, temp_settings


class RichClient(FakeClient):
    """Host routes the power tools use."""

    def __init__(self):
        super().__init__()
        self.calls = []
        self.models_data = {'backend': 'llamacpp', 'models': [
            {'name': 'qwen3-8b', 'path': r'C:\models\qwen3-8b.gguf', 'selected': True},
            {'name': 'gemma-12b', 'path': r'C:\models\gemma-12b.gguf'},
        ]}
        self.convs = [
            {'id': 7, 'titulo': 'Fix the tests', 'atualizado_em': 1_700_000_000},
            {'id': 9, 'titulo': 'Write docs', 'atualizado_em': 1_700_000_500},
        ]
        self.messages = {7: [{'role': 'user', 'content': 'why red?'}, {'role': 'assistant', 'content': 'A typo.'}]}
        self.active = []

    def models(self):
        return self.models_data

    def set_model(self, path):
        self.calls.append(('set_model', path))
        return {'ok': True}

    def thinking(self):
        return {'options': [{'value': 'low'}, {'value': 'medium'}, {'value': 'high'}], 'current': 'medium'}

    def tools(self):
        return []

    def conversations(self, folder):
        return self.convs

    def conversation(self, action, **kw):
        self.calls.append(('conversation', action, kw))
        if action == 'open':
            self.conversation_id = kw['conversation_id']
            return {'conversation_id': kw['conversation_id'], 'folder': None}
        if action == 'new':
            self.conversation_id = None
        return {'conversation_id': self.conversation_id}

    def history(self, cid, offset=None):
        items = self.messages.get(cid, [])
        start = 0 if offset is None else min(int(offset), len(items))
        return {'items': items[start:], 'total': len(items), 'offset': start, 'has_more': False}

    def skills(self):
        return {'catalog': {'skills': [{'name': 'tdd', 'description': 'Test first'},
                                       {'name': 'review', 'description': 'Review code'}]},
                'active': [{'name': n, 'description': ''} for n in self.active]}

    def set_skill(self, name, active):
        self.calls.append(('set_skill', name, active))
        if active:
            self.active.append(name)
        elif name in self.active:
            self.active.remove(name)
        return {'ok': True, 'active': self.active}

    backend_data = None
    presets_data = None

    def backend(self):
        return self.backend_data or {'backend': 'llamacpp', 'strata': {'preset': 'Qwen Flash', 'installed': True}}

    def backend_presets(self):
        if self.presets_data is not None:
            return self.presets_data
        return {'presets': [{'name': 'Qwen Flash', 'model': 'Qwen3.5-35B', 'context': 131072},
                            {'name': 'Gemma Fast', 'model': 'gemma-3-12b', 'context': 32768}]}

    def set_backend(self, backend, preset=None):
        self.calls.append(('set_backend', backend, preset))
        self.state_data = {**self.state_data, 'backend': backend, 'model': preset or self.state_data.get('model')}
        return {'ok': True, 'backend': backend, 'preset': preset}


def palette_entry(app, name):
    from App.tui import palette
    return next(e for e in palette.entries(app) if e.name == name)


def rich_session(folder, script=(), **kw):
    session = ScriptSession(script, folder=folder, **kw)
    session.client = RichClient()
    return session


class PaletteTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.folder = self.dir.name
        patcher = mock.patch('App.tui.app.settings_path', return_value=Path(self.folder) / 'cli-tui.json')
        patcher.start()
        self.addCleanup(patcher.stop)

    def app(self, session, **kw):
        from App.tui.app import VernaApp
        options = kw.pop('options', None) or cli_args.Options()
        return VernaApp(session, options, **kw)

    async def wait_for(self, pilot, condition, timeout=5.0):
        deadline = time.monotonic() + timeout
        while not condition():
            if time.monotonic() > deadline:
                self.fail('timed out waiting for the app')
            await pilot.pause(0.02)
        await pilot.pause()

    async def type_line(self, pilot, text):
        await pilot.press(*text)
        await pilot.press('enter')

    def notes(self, app):
        from App.tui.widgets import CommandOutput, StatusNote
        return [n.plain for n in app.chat.transcript.query(StatusNote)] + \
               [n.plain for n in app.chat.transcript.query(CommandOutput)]

    async def test_palette_lists_every_cli_command(self):
        from textual.command import CommandPalette
        from App.tui import palette
        session = rich_session(self.folder)
        app = self.app(session)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            names = {entry.name for entry in palette.entries(app)}
            for name in commands.COMMANDS:
                self.assertIn('/' + name, names)
            for action in ('Sessions', 'Files', 'Skills', 'Theme', 'Toggle side panel', 'Toggle deep research',
                           'Copy last answer', 'Export conversation', 'Keys'):
                self.assertIn(action, names)
            from App.tui.app import TUI_COMMANDS
            for name in TUI_COMMANDS:  # The app's own slash commands too.
                self.assertIn('/' + name, names)
            model = next(e for e in palette.entries(app) if e.name == '/model')
            self.assertEqual(model.key, 'ctrl+k')
            await pilot.press('ctrl+p')
            await self.wait_for(pilot, lambda: isinstance(app.screen, CommandPalette))
            await pilot.press(*'theme')
            await pilot.pause(0.3)
            with tempfile.TemporaryDirectory() as shots:
                app.save_screenshot('palette.svg', path=shots)
            await pilot.press('escape')

    async def test_slash_model_opens_picker_and_switches(self):
        from App.tui.pickers import PickerModal
        session = rich_session(self.folder)
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.type_line(pilot, '/model')
            await self.wait_for(pilot, lambda: isinstance(app.screen, PickerModal))
            self.assertEqual(app.screen.current, 0)  # The current model is marked.
            self.assertIn('qwen3-8b', app.screen.labels[0])
            await pilot.press('down', 'enter')
            await self.wait_for(pilot, lambda: ('set_model', r'C:\models\gemma-12b.gguf') in session.client.calls)
            await self.wait_for(pilot, lambda: any('Switched to gemma-12b' in n for n in self.notes(app)))
            # Ctrl+K opens the same picker; Esc cancels without switching.
            await pilot.press('ctrl+k')
            await self.wait_for(pilot, lambda: isinstance(app.screen, PickerModal))
            await pilot.press('escape')
            await self.wait_for(pilot, lambda: not isinstance(app.screen, PickerModal))
            self.assertEqual([c for c in session.client.calls if c[0] == 'set_model'],
                             [('set_model', r'C:\models\gemma-12b.gguf')])
            self.assertEqual(session.calls, [])  # Nothing went to the model.

    async def test_effort_and_permission_pickers(self):
        from App.tui.pickers import PickerModal
        session = rich_session(self.folder)
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.type_line(pilot, '/effort')
            await self.wait_for(pilot, lambda: isinstance(app.screen, PickerModal))
            self.assertEqual(app.screen.current, 1)  # medium
            await pilot.press('down', 'enter')
            await self.wait_for(pilot, lambda: session.effort == 'high')
            await self.type_line(pilot, '/permissions')
            await self.wait_for(pilot, lambda: isinstance(app.screen, PickerModal))
            from tools import permissions
            self.assertEqual(app.screen.labels, list(permissions.LEVELS))
            self.assertEqual(app.screen.current, list(permissions.LEVELS).index('ask'))
            target = list(permissions.LEVELS).index('read_only')
            app.screen.choose(target)
            await self.wait_for(pilot, lambda: session.permission == 'read_only')
            await self.type_line(pilot, '/effort low')  # With an argument: no picker.
            await self.wait_for(pilot, lambda: session.effort == 'low')

    async def test_slash_backend_picks_strata_and_a_preset(self):
        from App.tui.pickers import PickerModal
        session = rich_session(self.folder)
        app = self.app(session)
        async with app.run_test(size=(140, 36)) as pilot:
            toasts = capture_toasts(app)
            await pilot.pause()
            await self.wait_for(pilot, lambda: app.backend_name == 'llama.cpp')
            await self.type_line(pilot, '/backend')
            await self.wait_for(pilot, lambda: isinstance(app.screen, PickerModal))
            self.assertEqual(app.screen.labels, ['llama.cpp', 'Strata'])
            self.assertEqual(app.screen.current, 0)  # The current backend is marked.
            await pilot.press('down', 'enter')
            await self.wait_for(pilot, lambda: isinstance(app.screen, PickerModal) and 'preset' in app.screen.heading)
            self.assertEqual([label.split()[0] for label in app.screen.labels], ['Qwen', 'Gemma'])
            self.assertEqual(app.screen.current, 0)  # The saved preset.
            await pilot.press('down', 'enter')
            await self.wait_for(pilot, lambda: ('set_backend', 'strata', 'Gemma Fast') in session.client.calls)
            await self.wait_for(pilot, lambda: 'Backend switched to Strata.' in toasts)
            await self.wait_for(pilot, lambda: app.backend_name == 'Strata')
            self.assertIn('Strata', str(app.screen.query_one('#mode-line').content))
            self.assertEqual(session.calls, [])  # Nothing went to the model.
            # The palette's Backend entry opens the same picker; llama.cpp needs no preset.
            session.client.backend_data = {'backend': 'strata', 'strata': {'preset': 'Gemma Fast', 'installed': True}}
            palette_entry(app, 'Backend').run()
            await self.wait_for(pilot, lambda: isinstance(app.screen, PickerModal))
            self.assertEqual(app.screen.current, 1)
            await pilot.press('up', 'enter')
            await self.wait_for(pilot, lambda: ('set_backend', 'llamacpp', None) in session.client.calls)
            await self.wait_for(pilot, lambda: 'Backend switched to llama.cpp.' in toasts)
            await self.wait_for(pilot, lambda: app.backend_name == 'llama.cpp')

    async def test_slash_backend_without_presets_says_so(self):
        from App.tui.pickers import PickerModal
        session = rich_session(self.folder)
        session.client.presets_data = {'presets': [], 'error': 'The Strata presets could not be listed.'}
        app = self.app(session)
        async with app.run_test(size=(120, 36)) as pilot:
            toasts = capture_toasts(app)
            await pilot.pause()
            await self.type_line(pilot, '/backend strata')  # With an argument: straight to the presets.
            await self.wait_for(pilot, lambda: 'The Strata presets could not be listed.' in toasts)
            self.assertNotIsInstance(app.screen, PickerModal)
            session.client.presets_data = {'presets': []}
            await self.type_line(pilot, '/backend')
            await self.wait_for(pilot, lambda: isinstance(app.screen, PickerModal))
            await pilot.press('down', 'enter')
            await self.wait_for(pilot, lambda: any('No Strata presets' in t for t in toasts))
            self.assertFalse([c for c in session.client.calls if c[0] == 'set_backend'])

    async def test_backend_waits_for_the_running_turn(self):
        from App.tui.pickers import PickerModal
        session = rich_session(self.folder, [delta('working')], block=True)
        session.block_seconds = 30
        app = self.app(session)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await self.type_line(pilot, 'go')
            await self.wait_for(pilot, lambda: app.runner.busy and app.chat is not None)
            await self.type_line(pilot, '/backend llamacpp')
            palette_entry(app, 'Backend').run()
            await pilot.pause(0.2)
            self.assertNotIsInstance(app.screen, PickerModal)
            self.assertEqual([str(item) for item in app.queued], ['/backend llamacpp', 'Backend'])
            self.assertFalse([c for c in session.client.calls if c[0] == 'set_backend'])
            session.release.set()
            await self.wait_for(pilot, lambda: ('set_backend', 'llamacpp', None) in session.client.calls)
            await self.wait_for(pilot, lambda: isinstance(app.screen, PickerModal))  # Then the palette's picker.
            await pilot.press('escape')
            await self.wait_for(pilot, lambda: not app.queued and not app._inflight)

    async def test_sessions_modal_opens_conversation(self):
        from App.tui.pickers import SessionsModal
        session = rich_session(self.folder)
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await pilot.press('ctrl+l')
            await self.wait_for(pilot, lambda: isinstance(app.screen, SessionsModal))
            await pilot.press(*'fix')  # Search narrows the list.
            await pilot.pause(0.1)
            self.assertEqual(app.screen.visible_ids(), [7])
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: session.conversation_id == 7)
            await self.wait_for(pilot, lambda: app.chat is not None and app.screen is app.chat
                                and any(w.plain == 'why red?' for w in app.chat.transcript.query('UserMessage')))
            self.assertIn(('conversation', 'open', {'conversation_id': 7}), session.client.calls)

    async def test_bare_resume_opens_sessions_modal_at_start(self):
        from App.tui.pickers import SessionsModal
        session = rich_session(self.folder)
        app = self.app(session, options=cli_args.Options(resume=True))
        async with app.run_test(size=(100, 30)) as pilot:
            await self.wait_for(pilot, lambda: isinstance(app.screen, SessionsModal))
            await pilot.press('escape')

    async def test_skills_modal_toggles(self):
        from App.tui.pickers import SkillsModal
        session = rich_session(self.folder)
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            app.action_skills()
            await self.wait_for(pilot, lambda: isinstance(app.screen, SkillsModal))
            self.assertIn('Test first', app.screen.text)
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: ('set_skill', 'tdd', True) in session.client.calls)
            app.action_skills()
            await self.wait_for(pilot, lambda: isinstance(app.screen, SkillsModal) and app.screen.active == {'tdd'})
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: ('set_skill', 'tdd', False) in session.client.calls)

    async def test_file_finder_inserts_relative_path_and_skips_vendor_dirs(self):
        from App.tui.pickers import FileFinderModal, list_files
        root = Path(self.folder)
        for rel in ('src/app.py', 'src/util.py', 'README.md', 'node_modules/x/app.js', '.git/config',
                    '.venv/lib/site.py', '__pycache__/a.pyc', 'dist/app.js', 'build/app.js'):
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('x', encoding='utf-8')
        files = list_files(self.folder)
        self.assertEqual(sorted(files), ['README.md', 'src/app.py', 'src/util.py'])
        self.assertEqual(len(list_files(self.folder, limit=2)), 2)
        session = rich_session(self.folder)
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await pilot.press(*'look at ', '@')
            await self.wait_for(pilot, lambda: isinstance(app.screen, FileFinderModal))
            await self.wait_for(pilot, lambda: app.screen.loaded)
            await pilot.press(*'util')
            await pilot.pause(0.1)
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: not isinstance(app.screen, FileFinderModal))
            self.assertEqual(app.screen.query_one('#prompt').text, 'look at @src/util.py ')

    async def test_copy_and_export(self):
        session = rich_session(self.folder, [delta('The **answer**.')])
        app = self.app(session)
        copied = []
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.type_line(pilot, 'hi')
            await self.wait_for(pilot, lambda: app.turns_finished == 1)
            with mock.patch('pyperclip.copy', copied.append):
                await self.type_line(pilot, '/copy')
                await self.wait_for(pilot, lambda: copied)
            self.assertEqual(copied, ['The **answer**.'])
            session.conversation_id = 7
            await self.type_line(pilot, '/export')
            await self.wait_for(pilot, lambda: list(Path(self.folder).glob('verna-7-*.md')))
            path = next(Path(self.folder).glob('verna-7-*.md'))
            self.assertRegex(path.name, r'^verna-7-\d{8}-\d{4}\.md$')
            body = path.read_text(encoding='utf-8')
            self.assertIn('why red?', body)
            self.assertIn('A typo.', body)
            await self.wait_for(pilot, lambda: any(str(path) in n for n in self.notes(app)))

    async def test_theme_switch_persists(self):
        from App.tui.app import THEMES
        session = rich_session(self.folder)
        app = self.app(session)
        self.assertEqual(set(THEMES), {'verna-dark', 'verna-light', 'verna-contrast'})
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            self.assertEqual(app.theme, 'verna-dark')
            await self.type_line(pilot, '/theme light')
            await self.wait_for(pilot, lambda: app.theme == 'verna-light')
        saved = json.loads((Path(self.folder) / 'cli-tui.json').read_text(encoding='utf-8'))
        self.assertEqual(saved['theme'], 'verna-light')
        again = self.app(rich_session(self.folder))
        async with again.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            self.assertEqual(again.theme, 'verna-light')

    async def test_side_panel_shows_context_and_toggles(self):
        from tests.test_tui_home import text_of
        session = rich_session(self.folder, [ev('text', kind='context', used=8192, maximum=32768), delta('ok')])
        app = self.app(session)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            await self.type_line(pilot, 'hi')
            await self.wait_for(pilot, lambda: app.turns_finished == 1)
            side = app.chat.query_one('#side')
            self.assertTrue(side.display)
            await self.wait_for(pilot, lambda: '8,192' in text_of(side.query_one('#side-context')))
            context = text_of(side.query_one('#side-context'))
            self.assertIn('25%', context)
            self.assertIn('qwen3-8b', text_of(side.query_one('#side-model')))
            self.assertIn('ask', text_of(side.query_one('#side-permission')))
            self.assertIn('—', text_of(side.query_one('#side-changes')))
            self.assertIn(os.path.basename(self.folder), text_of(side.query_one('#side-folder')))
            for name in ('title', 'effort', 'engine', 'skills', 'plan'):
                side.query_one('#side-' + name)
            with tempfile.TemporaryDirectory() as shots:
                app.save_screenshot('side-panel.svg', path=shots)
            await pilot.press('ctrl+b')
            await pilot.pause()
            self.assertFalse(side.display)
            await pilot.press('ctrl+b')
            await pilot.pause()
            self.assertTrue(side.display)

    async def test_side_panel_hidden_when_narrow(self):
        session = rich_session(self.folder, [delta('ok')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.type_line(pilot, 'hi')
            await self.wait_for(pilot, lambda: app.turns_finished == 1)
            self.assertFalse(app.chat.query_one('#side').display)
            await pilot.press('ctrl+b')
            await pilot.pause()
            self.assertTrue(app.chat.query_one('#side').display)

    async def test_shell_escape_shows_block_and_goes_with_next_message(self):
        from App.tui.widgets import ToolBlock
        session = rich_session(self.folder, [delta('seen')])
        app = self.app(session)
        with mock.patch('App.cli.commands.run_shell', return_value=commands.ShellResult('x' * 30000, 0)) as run:
            async with app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                await self.type_line(pilot, '!dir')
                await self.wait_for(pilot, lambda: app.chat is not None and list(app.chat.transcript.query(ToolBlock)))
                run.assert_called_once_with('dir', self.folder)
                self.assertEqual(session.calls, [])
                await self.type_line(pilot, 'explain')
                await self.wait_for(pilot, lambda: app.turns_finished == 1)
        sent = session.calls[0]['text']
        self.assertTrue(sent.startswith('[Output of !dir (exit 0)]'))
        self.assertTrue(sent.endswith('\n\nexplain'))
        self.assertIn('[… output truncated]', sent)
        self.assertLess(len(sent), 20100)

    async def test_passthrough_slash_goes_to_model(self):
        session = rich_session(self.folder, [delta('ok')])
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.type_line(pilot, '/skill tdd')
            await self.wait_for(pilot, lambda: app.turns_finished == 1)
        self.assertEqual(session.calls[0]['text'], '/skill tdd')

    async def test_quit_while_busy_cancels_and_closes(self):
        from App.tui.modals import ConfirmModal
        session = rich_session(self.folder, [ev('confirm', id='c1', name='file_ops', args={'path': 'x'})],
                               block=True)
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.type_line(pilot, 'go')
            await self.wait_for(pilot, lambda: isinstance(app.screen, ConfirmModal))
            await pilot.press('ctrl+d')
        app.runner.join(5)
        self.assertEqual(session.answers, ['no'])
        self.assertGreaterEqual(session.cancels, 1)

    async def test_run_tui_closes_sessions_it_made(self):
        import App.tui
        from App.tui import app as app_module
        made = FakeConnection('cli')
        new = rich_session(self.folder)
        new.connection = made

        class Fake:
            return_code = 0

            def __init__(self, *a, **kw):
                self.created = [new]

            def run(self):
                pass

        with mock.patch.object(app_module, 'VernaApp', Fake):
            App.tui.run_tui(rich_session(self.folder), cli_args.Options())
        self.assertTrue(new.closed)
        self.assertTrue(made.closed)

    async def test_host_lost_reconnects_with_toast(self):
        first = rich_session(self.folder)
        first.conversation_id = 7
        second = rich_session(self.folder, [delta('back')])
        first.permission, first.effort = 'read_only', 'high'
        made = []

        def connect(folder, on_wait=None):
            on_wait()
            made.append(FakeConnection('cli'))
            return made[-1]

        def factory(conn, folder, options):
            made.append(options.resume)
            second.connection = conn
            return second

        app = self.app(first, connect=connect, session_factory=factory)
        toasts = []
        real_notify = app.notify

        def notify(message, *a, **kw):
            toasts.append(str(message))
            return real_notify(message, *a, **kw)

        app.notify = notify
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            first.lost = True
            threading.Thread(target=first.on_lost).start()  # Reader thread.
            await self.wait_for(pilot, lambda: app.session is second)
            self.assertTrue(first.closed)
            self.assertIs(app.runner.session, second)
            self.assertEqual((second.permission, second.effort), ('read_only', 'high'))
            self.assertEqual(made[1], '7')
            self.assertTrue(any('waiting to take over' in t for t in toasts))
            self.assertTrue(any('Reconnected' in t for t in toasts))
            await self.type_line(pilot, 'hello')
            await self.wait_for(pilot, lambda: app.turns_finished == 1)
        self.assertEqual(second.calls[0]['text'], 'hello')
        self.assertEqual(app.created, [second])


class ReviewFixTests(PaletteTests):
    """Fix round 1: Ctrl+Q, busy queueing, quitting while reconnecting, cancelled @."""

    # Run only this class's tests (not the inherited ones) through the shared helpers.
    for _name in [n for n in dir(PaletteTests) if n.startswith('test_')]:
        locals()[_name] = None
    del _name

    async def test_ctrl_q_cancels_denies_and_stops_pickers(self):
        from App.tui.modals import ConfirmModal
        session = rich_session(self.folder, [ev('confirm', id='c1', name='file_ops', args={'path': 'x'})],
                               block=True)
        app = self.app(session)
        picked = {}
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.type_line(pilot, 'go')
            await self.wait_for(pilot, lambda: isinstance(app.screen, ConfirmModal))
            picker = threading.Thread(target=lambda: picked.setdefault('value', app.pick('Pick', ['a'])))
            picker.start()
            await pilot.pause(0.3)
            await pilot.press('ctrl+q')
        picker.join(3)
        self.assertFalse(picker.is_alive())  # The waiting picker worker gave up.
        self.assertIsNone(picked['value'])
        app.runner.join(6)
        self.assertEqual(session.answers, ['no'])
        self.assertGreaterEqual(session.cancels, 1)

    async def test_pick_returns_once_app_stops(self):
        session = rich_session(self.folder)
        app = self.app(session)
        picked = {}
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            picker = threading.Thread(target=lambda: picked.setdefault('value', app.pick('Pick', ['a'])))
            picker.start()
            await pilot.pause(0.3)
            app.exit()  # Not through action_quit_app: only is_running changes.
        picker.join(3)
        self.assertFalse(picker.is_alive())
        self.assertIsNone(picked['value'])

    async def test_changing_commands_wait_for_the_turn(self):
        from App.tui.pickers import PickerModal, SessionsModal
        from App.tui.widgets import CommandOutput
        session = rich_session(self.folder, [delta('working')], block=True)
        session.block_seconds = 30
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.type_line(pilot, 'go')
            await self.wait_for(pilot, lambda: app.runner.busy and app.chat is not None)
            await self.type_line(pilot, '/model')
            await pilot.press('ctrl+l')
            await self.type_line(pilot, '/context')  # Read-only: runs now.
            await self.wait_for(pilot, lambda: any('Context:' in w.plain
                                                   for w in app.chat.transcript.query(CommandOutput)))
            self.assertNotIsInstance(app.screen, PickerModal)
            self.assertEqual(app.queued, ['/model', '/sessions'])
            self.assertIn('Queued: /model', self.notes(app))
            self.assertNotIn('set_model', [c[0] for c in session.client.calls])
            session.release.set()
            await self.wait_for(pilot, lambda: app.turns_finished == 1)
            await self.wait_for(pilot, lambda: isinstance(app.screen, PickerModal))  # /model, after the turn.
            await pilot.press('down', 'enter')
            await self.wait_for(pilot, lambda: isinstance(app.screen, SessionsModal))  # Then Ctrl+L.
            self.assertIn(('set_model', r'C:\models\gemma-12b.gguf'), session.client.calls)
            await pilot.press('escape')
            await self.wait_for(pilot, lambda: not app.queued and not app._inflight)
        self.assertEqual([c['text'] for c in session.calls], ['go'])

    async def test_shell_waits_for_the_turn(self):
        session = rich_session(self.folder, [delta('x')], block=True)
        session.block_seconds = 30
        app = self.app(session)
        with mock.patch('App.cli.commands.run_shell', return_value=commands.ShellResult('out', 0)) as run:
            async with app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                await self.type_line(pilot, 'go')
                await self.wait_for(pilot, lambda: app.runner.busy)
                await self.type_line(pilot, '!dir')
                await pilot.pause(0.2)
                run.assert_not_called()
                session.release.set()
                await self.wait_for(pilot, lambda: run.called and not app._inflight)

    async def test_quit_while_reconnecting_closes_new_session(self):
        first = rich_session(self.folder)
        second = rich_session(self.folder)
        entered, release = threading.Event(), threading.Event()
        conn = FakeConnection('cli')

        def connect(folder):
            entered.set()
            release.wait(5)
            return conn

        def factory(c, folder, options):
            second.connection = c
            return second

        app = self.app(first, connect=connect, session_factory=factory)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            first.lost = True
            threading.Thread(target=first.on_lost).start()
            await self.wait_for(pilot, entered.is_set)
            app.action_quit_app()
        release.set()
        deadline = time.monotonic() + 5
        while not (second.closed and conn.closed) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(second.closed)
        self.assertTrue(conn.closed)
        self.assertNotIn(second, app.created)

    async def test_cancelled_file_finder_removes_the_at(self):
        from App.tui.pickers import FileFinderModal
        session = rich_session(self.folder)
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await pilot.press(*'look at ', '@')
            await self.wait_for(pilot, lambda: isinstance(app.screen, FileFinderModal))
            await pilot.press('escape')
            await self.wait_for(pilot, lambda: not isinstance(app.screen, FileFinderModal))
            self.assertEqual(app.screen.query_one('#prompt').text, 'look at ')
            app.action_files()  # From the palette: '@' (or ' @') is added, and removed on cancel.
            await self.wait_for(pilot, lambda: isinstance(app.screen, FileFinderModal))
            app.action_files()  # Never a second finder on top.
            await pilot.pause()
            self.assertEqual(sum(isinstance(s, FileFinderModal) for s in app.screen_stack), 1)
            await pilot.press('escape')
            await self.wait_for(pilot, lambda: not isinstance(app.screen, FileFinderModal))
            self.assertEqual(app.screen.query_one('#prompt').text, 'look at ')


class LifecycleFixTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp_settings(self)

    async def test_turn_finished_error_still_frees_runner(self):
        from App.tui.app import VernaApp
        session = ScriptSession([delta('x')])
        app = VernaApp(session, cli_args.Options())
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await app.show_chat()
            from App.tui.bridge import TurnFinished
            app.runner._busy = True  # As after a turn thread ended, before the UI acknowledged it.
            with mock.patch.object(app.chat, 'turn_finished', side_effect=RuntimeError('boom')):
                with self.assertRaises(RuntimeError):
                    await app.on_turn_finished(TurnFinished(TurnResult('x', 'completed')))
            self.assertFalse(app.runner.busy)  # Never stuck busy after a rendering error.

    async def test_request_dismisses_picker_with_none(self):
        from App.tui.bridge import ConfirmRequest
        from App.tui.modals import ConfirmModal
        from App.tui.pickers import PickerModal
        session = ScriptSession([])
        from App.tui.app import VernaApp
        app = VernaApp(session, cli_args.Options())
        results = []
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            app.push_screen(PickerModal('Pick', ['a', 'b']), callback=results.append)
            await pilot.pause()
            answers = []
            app.post_message(ConfirmRequest({'id': 'c1', 'name': 'file_ops', 'args': {}}, answers.append))
            deadline = time.monotonic() + 5
            while not isinstance(app.screen, ConfirmModal) and time.monotonic() < deadline:
                await pilot.pause(0.02)
            self.assertEqual(results, [None])  # The picker's waiter got its answer.
            await pilot.press('n')
            await pilot.pause()
            self.assertEqual(answers, ['no'])


class FinalReviewTests(PaletteTests):
    """Final review: undo queues, stacked dialogs, events between turns, failed reconnects."""

    for _name in [n for n in dir(PaletteTests) if n.startswith('test_')]:
        locals()[_name] = None
    del _name

    def changes_session(self, script=(), **kw):
        session = rich_session(self.folder, script, **kw)
        session.client.changes = lambda diffs=True: {'tasks': [
            {'task_id': 't1', 'objective': 'Edit', 'files': [{'path': 'a.py', 'state': 'changed', 'diff': None}]}]}
        session.client.undo = lambda task_id, paths: {'results': [{'path': p, 'ok': True} for p in paths]}
        return session

    async def test_palette_undo_waits_for_the_turn_and_holds_the_queue(self):
        from App.tui.changes import UndoModal
        session = self.changes_session([delta('working')], block=True)
        session.block_seconds = 30
        app = self.app(session)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await self.type_line(pilot, 'go')
            await self.wait_for(pilot, lambda: app.runner.busy and app.chat is not None)
            undo = next(e for e in __import__('App.tui.palette', fromlist=['x']).entries(app) if e.name == 'Undo')
            undo.run()  # As chosen in the palette.
            await self.type_line(pilot, 'next')
            await pilot.pause(0.2)
            self.assertNotIsInstance(app.screen, UndoModal)
            self.assertEqual([str(item) for item in app.queued], ['Undo', 'next'])
            self.assertIn('Queued: Undo', self.notes(app))
            session.release.set()
            await self.wait_for(pilot, lambda: isinstance(app.screen, UndoModal))
            await pilot.pause(0.3)
            self.assertEqual(len(session.calls), 1)  # 'next' waits while the undo screen is open.
            await pilot.press('escape')
            await self.wait_for(pilot, lambda: len(session.calls) == 2)
        self.assertEqual(session.calls[1]['text'], 'next')

    async def test_expired_request_under_a_picker_answers_the_picker(self):
        from textual.screen import ModalScreen
        from App.tui.bridge import ConfirmRequest, RequestExpired
        from App.tui.modals import ConfirmModal
        from App.tui.pickers import PickerModal
        app = self.app(rich_session(self.folder))
        results, answers = [], []
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            app.post_message(ConfirmRequest({'id': 'c1', 'name': 'file_ops', 'args': {}}, answers.append))
            await self.wait_for(pilot, lambda: isinstance(app.screen, ConfirmModal))
            app.push_screen(PickerModal('Pick', ['a', 'b']), callback=results.append)
            await self.wait_for(pilot, lambda: isinstance(app.screen, PickerModal))
            app.post_message(RequestExpired('c1'))
            await self.wait_for(pilot, lambda: not isinstance(app.screen, ModalScreen))
            self.assertEqual(results, [None])  # The picker's waiter is answered, never dropped.
            self.assertEqual(set(answers), {'no'})  # (reply is first-answer-wins; it may be told twice.)

    async def test_idle_model_event_updates_mode_line_with_a_toast(self):
        session = rich_session(self.folder, [delta('ok')], block=True)
        session.block_seconds = 0.5
        idle, taken_while_busy = [], []
        app = self.app(session)

        def take_idle_events():
            taken_while_busy.append(app.runner.busy)
            events, idle[:] = list(idle), []
            return events

        session.take_idle_events = take_idle_events
        toasts = capture_toasts(app)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await self.type_line(pilot, 'hi')
            await self.wait_for(pilot, lambda: app.turns_finished == 1)
            session.client.state_data = dict(session.client.state_data, model=r'C:\models\gemma-12b.gguf')
            idle.append(ev('model', path=r'C:\models\gemma-12b.gguf'))  # Broadcast between turns.
            await self.wait_for(pilot, lambda: 'Model switched to gemma-12b.' in toasts)
            self.assertEqual(app.model_name, 'gemma-12b')
            mode_line = app.chat.query_one('#mode-line').render()
            self.assertIn('gemma-12b', getattr(mode_line, 'plain', str(mode_line)))
        self.assertTrue(taken_while_busy)
        self.assertNotIn(True, taken_while_busy)  # Never during a turn: those events are run_turn's.

    async def test_idle_backend_switch_from_another_terminal(self):
        session = rich_session(self.folder)
        idle = []

        def take_idle_events():
            events, idle[:] = list(idle), []
            return events

        session.take_idle_events = take_idle_events
        app = self.app(session)
        toasts = capture_toasts(app)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await self.wait_for(pilot, lambda: app.backend_name == 'llama.cpp')
            session.client.state_data = dict(session.client.state_data, backend='strata', model='Gemma Fast')
            idle.append(ev('model', path='Gemma Fast', unloaded=False, backend='strata', switched=True))
            await self.wait_for(pilot, lambda: 'Backend switched to Strata.' in toasts)
            await self.wait_for(pilot, lambda: app.model_name == 'Gemma Fast' and app.backend_name == 'Strata')
            self.assertIn('Gemma Fast · Strata', str(app.screen.query_one('#mode-line').content))
            self.assertEqual(toasts.count('Backend switched to Strata.'), 1)

    async def test_failed_reconnect_says_queued_items_wait(self):
        from App.tui.widgets import StatusNote
        session = rich_session(self.folder)
        tries = []

        def connect(folder, on_wait=None):
            tries.append(folder)
            raise RuntimeError('no engine')

        app = self.app(session, connect=connect)
        toasts = capture_toasts(app)
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            await app.show_chat()
            app.queue('hello')
            session.lost = True
            app.start_reconnect()
            await self.wait_for(pilot, lambda: len(tries) == 1 and not app._reconnecting)
            notes = [n.plain for n in app.chat.transcript.query(StatusNote)]
            self.assertTrue(any('next successful reconnect' in n for n in notes), notes)
            self.assertTrue(any('next successful reconnect' in t for t in toasts), toasts)
            self.assertEqual(app.queued, ['hello'])
            await self.type_line(pilot, 'again')  # Sending tries to reconnect again.
            await self.wait_for(pilot, lambda: len(tries) == 2 and not app._reconnecting)
            self.assertEqual(app.queued, ['hello', 'again'])


class QuitPromptlyTests(unittest.TestCase):
    """Quitting never waits for host calls still running: they run on daemon threads, not on
    Textual thread workers (``asyncio.run`` would wait for those at exit)."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.folder = self.dir.name
        patcher = mock.patch('App.tui.app.settings_path', return_value=Path(self.folder) / 'cli-tui.json')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.release = threading.Event()
        self.addCleanup(self.release.set)
        self.entered = threading.Event()

    def slow(self, result=None):
        def call(*args, **kwargs):
            self.entered.set()
            self.release.wait(30)
            return result
        return call

    @staticmethod
    async def wait_for(pilot, condition, timeout=5.0):
        deadline = time.monotonic() + timeout
        while not condition():
            if time.monotonic() > deadline:
                raise AssertionError('timed out waiting for the app')
            await pilot.pause(0.02)

    def quit_seconds(self, app, drive) -> float:
        """Run ``app`` as ``app.run`` does (its own ``asyncio.run``), let ``drive`` start a slow
        host call, press Ctrl+D and return how long until ``asyncio.run`` came back."""
        import asyncio
        times, errors = {}, []

        async def main():
            async with app.run_test(size=(100, 30)) as pilot:
                await pilot.pause()
                await drive(pilot)
                await self.wait_for(pilot, self.entered.is_set)
                times['quit'] = time.monotonic()
                await pilot.press('ctrl+d')

        def target():
            try:
                asyncio.run(main())
            except BaseException as exc:  # Reported below.
                errors.append(exc)
            times['done'] = time.monotonic()

        thread = threading.Thread(target=target, daemon=True)
        thread.start()
        thread.join(15)
        self.assertFalse(thread.is_alive(), 'quitting waited for the host call')
        if errors:
            raise errors[0]
        return times['done'] - times['quit']

    def test_quit_during_slow_set_model_returns_promptly(self):
        from App.tui.app import VernaApp
        from App.tui.pickers import PickerModal
        session = rich_session(self.folder)
        session.client.set_model = self.slow({'ok': True})
        app = VernaApp(session, cli_args.Options())

        async def drive(pilot):
            await pilot.press(*'/model')
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: isinstance(app.screen, PickerModal))
            await pilot.press('down', 'enter')

        self.assertLess(self.quit_seconds(app, drive), 2.5)

    def test_quit_during_slow_undo_returns_promptly(self):
        from App.tui.app import VernaApp
        from App.tui.changes import UndoModal
        session = rich_session(self.folder)
        session.client.changes = lambda diffs=True: {'tasks': [
            {'task_id': 't1', 'objective': 'Edit', 'files': [{'path': 'a.py', 'state': 'changed', 'diff': None}]}]}
        session.client.undo = self.slow({'results': []})
        app = VernaApp(session, cli_args.Options())

        async def drive(pilot):
            app.action_undo()
            await self.wait_for(pilot, lambda: isinstance(app.screen, UndoModal))
            await pilot.pause()
            await pilot.press('r')

        self.assertLess(self.quit_seconds(app, drive), 2.5)

    def test_quit_during_slow_cancel_returns_promptly(self):
        from App.tui.app import VernaApp
        session = rich_session(self.folder, [delta('working')], block=True)
        session.block_seconds = 30
        session.cancel = self.slow(True)
        app = VernaApp(session, cli_args.Options())

        async def drive(pilot):
            await pilot.press('g', 'o')
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: app.runner.busy and app.chat is not None)
            await pilot.press('escape')

        self.assertLess(self.quit_seconds(app, drive), 2.5)

    def test_quit_during_slow_reconnect_returns_promptly(self):
        from App.tui.app import VernaApp
        session = rich_session(self.folder)
        app = VernaApp(session, cli_args.Options(), connect=self.slow(FakeConnection('cli')),
                       session_factory=lambda c, folder, options: rich_session(self.folder))

        async def drive(pilot):
            session.lost = True
            app.start_reconnect()

        self.assertLess(self.quit_seconds(app, drive), 2.5)


from tests.inference_isolation import isolate_module  # noqa: E402

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
