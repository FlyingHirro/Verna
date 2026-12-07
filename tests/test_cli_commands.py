"""Slash commands, @mentions, !shell and the reconnect helper the full-screen app uses.

Ported from the removed inline-REPL tests: everything here is App.cli code that App/tui still calls.
"""
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

from App.cli import commands
from App.cli.args import Options
from App.cli.session_types import TurnResult



class MentionAndShellTests(unittest.TestCase):
    def test_parse_mentions_file_vs_name(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, 'src'))
            path = os.path.join(d, 'src', 'app.py')
            with open(path, 'w') as f:
                f.write('x')
            text, files = commands.parse_mentions('look at @src/app.py and @review-code and @missing.txt', d)
            self.assertEqual(files, [os.path.abspath(path)])
            self.assertNotIn('app.py', text)
            self.assertIn('@review-code', text)
            self.assertIn('@missing.txt', text)

    def test_run_shell_captures_output_in_folder(self):
        with tempfile.TemporaryDirectory() as d:
            res = commands.run_shell('cd' if os.name == 'nt' else 'pwd', d)
            self.assertEqual(res.code, 0)
            self.assertEqual(os.path.normcase(os.path.realpath(res.output.strip())),
                             os.path.normcase(os.path.realpath(d)))
            self.assertEqual(commands.run_shell('exit 3', d).code, 3)


class FakeHost:
    def __init__(self, count):
        self.count = count

    def client_count(self):
        return self.count


class FakeConnection:
    def __init__(self, owner='cli', owned=None):
        self.owner = owner
        self.owned = owned
        self.closed = False

    def close(self):
        self.closed = True


class FakeClient:
    def __init__(self):
        self.base_url = 'http://127.0.0.1:5555'
        self.project = None
        self.conversation_id = None
        self.calls = []
        self.model_list = [
            {'name': 'Qwen 3 8B', 'path': r'C:\models\qwen3-8b.gguf', 'selected': True},
            {'name': 'Gemma 3 12B', 'path': r'C:\models\gemma-3-12b.gguf', 'selected': False},
        ]
        self.thinking_data = {'options': [{'value': 'low', 'label': 'Low'}, {'value': 'high', 'label': 'High'}],
                              'current': 'low'}
        self.convs = [
            {'id': 7, 'titulo': 'Fix the tests', 'atualizado_em': 1700000000.0, 'preview': 'ok'},
            {'id': 9, 'titulo': 'Write docs', 'atualizado_em': 1700100000.0, 'preview': 'done'},
        ]

    def models(self):
        return {'directory': r'C:\models', 'models': self.model_list, 'loaded': True}

    def set_model(self, path):
        self.calls.append(('set_model', path))
        return {'ok': True, 'thinking': self.thinking_data['options']}

    def unload_model(self):
        self.calls.append(('unload_model',))
        return {'ok': True}

    def thinking(self):
        return self.thinking_data

    def tools(self):
        return [{'name': 'file_ops', 'description': 'Read and write files.'},
                {'name': 'run_command', 'description': 'Run a shell command.'}]

    def skills(self):
        return {'catalog': {'skills': [{'name': 'review-code', 'description': 'Review code'}]}, 'active': []}

    def set_skill(self, name, active):
        return {'ok': True, 'active': [name] if active else []}

    def conversations(self, folder):
        self.calls.append(('conversations', folder))
        return list(self.convs)

    def history(self, cid, offset=None):
        self.calls.append(('history', cid, offset))
        items = [{'id': 1, 'role': 'user', 'content': 'hello there'},
                 {'id': 2, 'role': 'assistant', 'content': 'Hi! How can I help?'}]
        return {'items': [] if offset else items, 'offset': 0, 'total': 2, 'has_more': False}

    def conversation(self, action, **kw):
        self.calls.append(('conversation', action, kw))
        if action == 'new':
            self.conversation_id = None
        elif action == 'open':
            self.conversation_id = kw.get('conversation_id')
        return {'conversation_id': self.conversation_id, **({'title': kw['title']} if 'title' in kw else {})}

    def state(self):
        return {'owner': 'cli', 'model': r'C:\models\qwen3-8b.gguf', 'context': 32768, 'loaded': True,
                'queue_length': 0, 'permission_default': 'ask', 'conversation_id': self.conversation_id,
                'folder': None}

    def cancel(self):
        self.calls.append(('cancel',))
        return {'ok': True}


class FakeSession:
    def __init__(self, folder, connection=None, script=None):
        self.client = FakeClient()
        self.connection = connection or FakeConnection('cli', owned=(object(), FakeHost(1)))
        self.folder = folder
        self.conversation_id = 5
        self.permission = 'ask'
        self.effort = None
        self.deep_next = False
        self.lost = False
        self.turns = []
        self.script = script  # callable(session, text, on_event, on_confirm, on_menu) -> TurnResult
        self.cancels = 0
        self.on_cancel = None
        self.closed = False
        self.idle = []

    def cancel(self):
        self.cancels += 1
        if self.on_cancel:
            self.on_cancel()
        return True

    def close(self):
        self.closed = True

    def take_idle_events(self):
        events, self.idle = self.idle, []
        return events

    def run_turn(self, text, *, attachments=(), autonomous=False, on_event, on_confirm, on_menu):
        self.turns.append((text, tuple(attachments), autonomous))
        if self.script:
            return self.script(self, text, on_event, on_confirm, on_menu)
        return TurnResult('ok', 'completed')


def make_ctx(session, pick=None):
    return commands.ReplContext(session=session, state={}, pick=pick)


class DispatchTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.session = FakeSession(self.dir.name)
        self.ctx = make_ctx(self.session)

    def test_dispatch_known_unknown_and_passthrough(self):
        res = commands.dispatch('/help', self.ctx)
        self.assertIsInstance(res, commands.CommandResult)
        for word in ('/model', '/effort', '/resume', '/auto', 'Shift+Enter'):
            self.assertIn(word, res.output)
        self.assertEqual(commands.dispatch('/nope', self.ctx).output, 'Unknown command /nope. Type /help.')
        self.assertIsNone(commands.dispatch('/skill review-code', self.ctx))
        self.assertIsNone(commands.dispatch('/skills', self.ctx))
        self.assertIsNone(commands.dispatch('/skill off review-code', self.ctx))
        self.assertIsNone(commands.dispatch('hello /model', self.ctx))
        self.assertTrue(commands.dispatch('/exit', self.ctx).exit)
        self.assertTrue(commands.dispatch('/quit', self.ctx).exit)
        res = commands.dispatch('/auto fix the build', self.ctx)
        self.assertEqual((res.send, res.autonomous), ('fix the build', True))
        self.assertIn('Usage', commands.dispatch('/auto', self.ctx).output)
        commands.dispatch('/deep', self.ctx)
        self.assertTrue(self.session.deep_next)
        commands.dispatch('/deep', self.ctx)
        self.assertFalse(self.session.deep_next)
        commands.dispatch('/new', self.ctx)
        self.assertIn(('conversation', 'new', {}), self.session.client.calls)
        self.assertIsNone(self.session.conversation_id)
        commands.dispatch('/clear', self.ctx)
        commands.dispatch('/rename  Better title ', self.ctx)
        self.assertIn(('conversation', 'rename', {'title': 'Better title'}), self.session.client.calls)
        self.session.client.conversation_id = self.session.conversation_id = 5
        hist = commands.dispatch('/history', self.ctx).output
        self.assertIn('hello there', hist)
        self.assertIn('How can I help?', hist)
        status = commands.dispatch('/status', self.ctx).output
        for word in ('this terminal', 'qwen3-8b', 'ask', self.dir.name):
            self.assertIn(word, status)
        self.ctx.state.update(ctx_used=100, ctx_max=1000)
        self.assertIn('100 / 1000', commands.dispatch('/context', self.ctx).output)
        tools = commands.dispatch('/tools', self.ctx).output
        self.assertIn('file_ops', tools)
        self.assertIn('run_command', tools)

    def test_effort_validates_against_model_options(self):
        self.assertIn('low', commands.dispatch('/effort', self.ctx).output)
        commands.dispatch('/effort high', self.ctx)
        self.assertEqual(self.session.effort, 'high')
        commands.dispatch('/effort Low', self.ctx)
        self.assertEqual(self.session.effort, 'low')
        out = commands.dispatch('/effort turbo', self.ctx).output
        self.assertIn('Unknown effort level turbo', out)
        self.assertIn('low, high', out)
        self.assertEqual(self.session.effort, 'low')

    def test_permissions_sets_session_only(self):
        with mock.patch('tools.permissions.set_level') as set_level, \
                mock.patch('tools.permissions.get_level', return_value='ask'):
            out = commands.dispatch('/permissions', self.ctx).output
            self.assertIn('ask', out)
            self.assertIn('yolo', out)
            commands.dispatch('/permissions full_access', self.ctx)  # old name still accepted
            self.assertEqual(self.session.permission, 'yolo')
            out = commands.dispatch('/permissions everything', self.ctx).output
            self.assertIn('Unknown permission level', out)
            self.assertEqual(self.session.permission, 'yolo')
            set_level.assert_not_called()

    def test_model_switch_lists_and_switches(self):
        out = commands.dispatch('/model', self.ctx).output
        self.assertIn('* Qwen 3 8B', out)
        self.assertIn('  Gemma 3 12B', out)
        commands.dispatch('/model gemma', self.ctx)
        self.assertIn(('set_model', r'C:\models\gemma-3-12b.gguf'), self.session.client.calls)
        commands.dispatch('/model QWEN3-8B', self.ctx)
        self.assertIn(('set_model', r'C:\models\qwen3-8b.gguf'), self.session.client.calls)
        self.assertIn('Several models match', commands.dispatch('/model 3', self.ctx).output)
        self.assertIn('No model matches', commands.dispatch('/model llama', self.ctx).output)
        commands.dispatch('/model unload', self.ctx)
        self.assertIn(('unload_model',), self.session.client.calls)
        picked = []
        ctx = make_ctx(self.session, pick=lambda title, labels: picked.append(labels) or 1)
        self.session.client.calls.clear()
        commands.dispatch('/model', ctx)
        self.assertEqual(self.session.client.calls, [('set_model', r'C:\models\gemma-3-12b.gguf')])
        self.assertTrue(picked[0][0].startswith('* '))
        # A model switch drops an effort level the new model does not offer.
        self.session.effort = 'ultra'
        commands.dispatch('/model gemma', self.ctx)
        self.assertIsNone(self.session.effort)

    def test_resume_lists_folder_conversations(self):
        out = commands.dispatch('/resume', self.ctx).output
        self.assertIn(('conversations', self.dir.name), self.session.client.calls)
        self.assertIn('Fix the tests', out)
        self.assertIn('Write docs', out)
        labels_seen = []
        ctx = make_ctx(self.session, pick=lambda title, labels: labels_seen.append(labels) or 1)
        res = commands.dispatch('/resume', ctx)
        self.assertIn(('conversation', 'open', {'conversation_id': 9}), self.session.client.calls)
        self.assertEqual(self.session.conversation_id, 9)
        self.assertIn('Write docs', res.output)
        self.assertIn('2 messages', labels_seen[0][0])
        commands.dispatch('/resume 7', self.ctx)
        self.assertEqual(self.session.conversation_id, 7)
        self.assertIn('not a conversation id', commands.dispatch('/resume abc', self.ctx).output)
        self.session.client.convs = []
        self.assertIn('No conversations', commands.dispatch('/resume', self.ctx).output)
        self.session.client.convs = [{'id': 3, 'titulo': 'x', 'atualizado_em': 0, 'preview': ''}]
        commands.dispatch('/resume', make_ctx(self.session, pick=lambda title, labels: None))
        self.assertEqual(self.session.conversation_id, 7)


class CarryOverTests(unittest.TestCase):
    def test_parse_mentions_keeps_whitespace_elsewhere(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, 'a.py'), 'w').close()
            text, files = commands.parse_mentions('fix @a.py\n    def f():\n        return  1', d)
            self.assertEqual(text, 'fix\n    def f():\n        return  1')
            self.assertEqual(files, [os.path.join(os.path.abspath(d), 'a.py')])
            self.assertEqual(commands.parse_mentions('@a.py  explain  this', d)[0], ' explain  this')
            self.assertEqual(commands.parse_mentions('see @a.py, then go', d)[0], 'see, then go')

    def test_run_shell_does_not_wait_for_stdin(self):
        with tempfile.TemporaryDirectory() as d:
            start = time.monotonic()
            res = commands.run_shell('set /p X=', d, timeout=20)
            self.assertLess(time.monotonic() - start, 10)
            self.assertNotEqual(res.code, 124)

    def test_run_shell_timeout_kills_process_tree(self):
        with tempfile.TemporaryDirectory() as d:
            start = time.monotonic()
            # On Linux the grandchild `sleep` keeps the pipe open unless the whole group is killed.
            slow = 'ping -n 30 127.0.0.1' if os.name == 'nt' else 'sleep 30 | cat; echo never'
            res = commands.run_shell(slow, d, timeout=1)
            self.assertEqual(res.code, 124)
            self.assertIn('timed out', res.output)
            self.assertLess(time.monotonic() - start, 15)

    @unittest.skipUnless(os.name == 'nt', 'console code pages are Windows-only')
    def test_run_shell_decodes_oem_output(self):
        import ctypes
        cp = ctypes.windll.kernel32.GetOEMCP()
        self.assertEqual(commands.decode_output('ação ✓'.encode('utf-8')), 'ação ✓')
        raw = b'caf\x82\r\nnext'
        with mock.patch.object(commands, '_console_code_page', return_value=0):
            self.assertEqual(commands.decode_output(raw), raw.decode(f'cp{cp}', 'replace').replace('\r\n', '\n'))


class CommandNameTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.session = FakeSession(self.dir.name)

    def test_command_name_splits_on_any_whitespace(self):
        ctx = make_ctx(self.session)
        res = commands.dispatch('/auto\nfix x', ctx)
        self.assertEqual((res.send, res.autonomous), ('fix x', True))
        commands.dispatch('/model\tgemma', ctx)
        self.assertIn(('set_model', r'C:\models\gemma-3-12b.gguf'), self.session.client.calls)
        self.assertIsNone(commands.dispatch('/skill\treview-code', ctx))


class ConversationFolderTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def test_resume_of_a_chat_from_another_folder_says_where_tools_run(self):
        session = FakeSession(self.dir.name)
        elsewhere = os.path.join(self.dir.name, 'elsewhere')
        real = session.client.conversation
        session.client.conversation = lambda action, **kw: {**real(action, **kw),
                                                           **({'folder': elsewhere} if action == 'open' else {})}
        res = commands.dispatch('/resume 9', make_ctx(session))
        self.assertIn(f'This chat belongs to {elsewhere}; tools will run there.', res.output)
        session.client.conversation = lambda action, **kw: {**real(action, **kw), 'folder': self.dir.name}
        self.assertNotIn('belongs to', commands.dispatch('/resume 9', make_ctx(session)).output)


class ReconnectHelperTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def test_shared_reconnect_helper_passes_on_wait_and_closes_on_failure(self):
        from App.cli.reconnect import reconnect
        old = FakeSession(self.dir.name)
        old.permission, old.effort = 'read_only', 'low'
        waited, conns = [], []

        def connect(folder, on_wait=None):
            on_wait()
            conns.append(FakeConnection('cli'))
            return conns[-1]

        new = FakeSession(self.dir.name)
        got = reconnect(old, Options(prompt='x', continue_latest=True), connect=connect,
                        session_factory=lambda c, f, o: (waited.append(o), new)[1],
                        on_wait=lambda: waited.append('wait'))
        self.assertIs(got, new)
        self.assertTrue(old.closed)
        self.assertEqual(waited[0], 'wait')
        self.assertEqual((waited[1].resume, waited[1].prompt, waited[1].continue_latest), ('5', None, False))
        self.assertEqual((new.permission, new.effort), ('read_only', 'low'))

        def broken(c, f, o):
            raise KeyError('client_id')

        with self.assertRaises(KeyError):
            reconnect(FakeSession(self.dir.name), Options(), connect=lambda folder: conns.append(
                FakeConnection('cli')) or conns[-1], session_factory=broken)
        self.assertTrue(conns[-1].closed)  # Never leak the new connection.

    def test_reconnect_options_match_real_session(self):
        """The app's default factory builds a real Session that reopens the same conversation."""
        from App.cli.reconnect import reconnect
        from App.cli.session import Session
        from App.tui.app import _default_session_factory
        made = []

        class Client:
            conversation_id = None
            closed = threading.Event()

            def open_session(self, folder, conversation_id=None, continue_latest=False):
                made.append((folder, conversation_id, continue_latest))

            def events(self, after=0):
                self.closed.wait(20)  # A live stream stays open until close_events().
                return iter(())

            def close_events(self):
                self.closed.set()

        old = FakeSession(self.dir.name)
        old.permission, old.effort = 'read_only', 'high'
        conn = FakeConnection('cli')
        conn.client = Client()
        with mock.patch('tools.permissions.get_level', return_value='ask'):
            new = reconnect(old, Options(prompt=None, model='qwen', continue_latest=True),
                            connect=lambda folder: conn, session_factory=_default_session_factory)
        try:
            self.assertIsInstance(new, Session)
            self.assertTrue(old.closed)
            self.assertEqual(made[0], (self.dir.name, 5, False))
            self.assertEqual((new.permission, new.effort), ('read_only', 'high'))
        finally:
            new.close()


class ModelSwitchMessagesTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def test_switch_says_loading_and_desktop_effect(self):
        said = []
        session = FakeSession(self.dir.name, connection=FakeConnection('desktop'))
        ctx = commands.ReplContext(session=session, state={}, say=said.append)
        res = commands.dispatch('/model gemma', ctx)
        self.assertEqual(said, ['Loading Gemma 3 12B…'])
        self.assertIn('Switched to Gemma 3 12B.', res.output)
        self.assertIn('desktop app', res.output)
        res = commands.dispatch('/model unload', ctx)
        self.assertIn('desktop app', res.output)
        session = FakeSession(self.dir.name, connection=FakeConnection('cli', owned=(object(), FakeHost(1))))
        res = commands.dispatch('/model gemma', commands.ReplContext(session=session, state={}))
        self.assertNotIn('desktop', res.output)


class StrataClient(FakeClient):
    """What the host answers when Strata is the active backend: presets, not GGUFs."""

    def __init__(self, presets=None, stopped=True, error=None):
        super().__init__()
        self.model_list = presets if presets is not None else [
            {'name': 'Qwen Flash', 'path': 'Qwen Flash', 'backend': 'strata', 'model': 'Qwen3.5-35B', 'selected': True},
            {'name': 'Gemma Fast', 'path': 'Gemma Fast', 'backend': 'strata', 'model': None, 'selected': False}]
        self.stopped, self.error = stopped, error

    def models(self):
        return {'backend': 'strata', 'directory': '', 'models': self.model_list, 'loaded': False,
                **({'error': self.error} if self.error else {})}

    def set_model(self, path):
        self.calls.append(('set_model', path))
        return {'ok': True, 'backend': 'strata', 'preset': path}

    def unload_model(self):
        self.calls.append(('unload_model',))
        return {'ok': True, 'backend': 'strata', 'stopped': self.stopped}

    def state(self):
        return {**super().state(), 'backend': 'strata', 'model': 'Qwen Flash', 'loaded': False}


class StrataModelCommandTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.session = FakeSession(self.dir.name)
        self.said = []
        self.ctx = commands.ReplContext(session=self.session, state={}, say=self.said.append)

    def use(self, client):
        self.session.client = client
        return client

    def test_model_lists_and_picks_strata_presets(self):
        client = self.use(StrataClient())
        out = commands.dispatch('/model', self.ctx).output
        self.assertIn('* Qwen Flash  (Strata preset: Qwen3.5-35B)', out)
        self.assertIn('  Gemma Fast  (Strata preset)', out)
        self.assertNotIn('.gguf', out)
        res = commands.dispatch('/model gemma', self.ctx)
        self.assertEqual(client.calls, [('set_model', 'Gemma Fast')])
        self.assertIn('Strata preset Gemma Fast', res.output)
        self.assertIn('next message', res.output)
        self.assertIn('must be stopped there first', res.output)
        self.assertEqual(self.said, [])  # Nothing is loaded here: no "Loading…" line.

    def test_model_unload_under_strata_says_what_happened(self):
        self.use(StrataClient(stopped=True))
        self.assertIn('Strata model stopped', commands.dispatch('/model unload', self.ctx).output)
        self.use(StrataClient(stopped=False))
        self.assertIn('stop it in the Strata app', commands.dispatch('/model unload', self.ctx).output)

    def test_no_presets_or_listing_error(self):
        self.use(StrataClient(presets=[]))
        self.assertIn('No Strata presets found', commands.dispatch('/model', self.ctx).output)
        client = self.use(StrataClient(error='The active backend is Strata and its presets could not be listed; '
                                             'pick a preset in the desktop Settings.'))
        self.assertIn('desktop Settings', commands.dispatch('/model x', self.ctx).output)
        self.assertEqual(client.calls, [])

    def test_status_shows_backend_and_model(self):
        self.use(StrataClient())
        out = commands.dispatch('/status', self.ctx).output
        self.assertRegex(out, r'Backend:\s+Strata')
        self.assertIn('Qwen Flash (not loaded)', out)
        self.use(FakeClient())
        self.assertRegex(commands.dispatch('/status', self.ctx).output, r'Backend:\s+llama\.cpp')

    def test_model_flag_picks_a_preset_without_loading_notice(self):
        from App.cli.session import ModelChoiceError, Session
        session = Session.__new__(Session)  # select_model only needs the client.
        session.client = StrataClient()
        loading = []
        self.assertEqual(session.select_model('gemma fast', on_loading=loading.append), 'Gemma Fast')
        self.assertEqual(session.client.calls, [('set_model', 'Gemma Fast')])
        self.assertEqual(loading, [])
        session.client = StrataClient(presets=[])
        with self.assertRaisesRegex(ModelChoiceError, 'No Strata presets'):
            session.select_model('x')
        session.client = StrataClient(error='presets could not be listed')
        with self.assertRaisesRegex(ModelChoiceError, 'could not be listed'):
            session.select_model('x')


if __name__ == '__main__':
    unittest.main()

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())
