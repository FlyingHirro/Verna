import io
import os
import tempfile
import unittest

from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.keys import Keys
from prompt_toolkit.key_binding.key_processor import KeyPress
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from App.cli import approvals, commands, keys
from App.cli.render import Renderer


class ShiftEnterTests(unittest.TestCase):
    def test_shift_enter_maps_to_newline(self):
        from prompt_toolkit.input import win32
        from prompt_toolkit.win32_types import KEY_EVENT_RECORD
        self.assertTrue(keys.install_shift_enter())
        reader = win32.ConsoleInputReader.__new__(win32.ConsoleInputReader)

        def record(shift):
            ev = KEY_EVENT_RECORD()
            ev.KeyDown = True
            ev.VirtualKeyCode = 0x0D
            ev.uChar.UnicodeChar = '\r'
            ev.ControlKeyState = 0x0010 if shift else 0
            return ev

        self.assertEqual(reader._event_to_key_presses(record(True)), [KeyPress(Keys.ControlJ, '\n')])
        plain = reader._event_to_key_presses(record(False))
        self.assertEqual([k.key for k in plain], [Keys.ControlM])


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
            res = commands.run_shell('cd', d)
            self.assertEqual(res.code, 0)
            self.assertEqual(os.path.normcase(os.path.realpath(res.output.strip())),
                             os.path.normcase(os.path.realpath(d)))
            self.assertEqual(commands.run_shell('exit 3', d).code, 3)


class ConfirmTests(unittest.TestCase):
    def _ask(self, data):
        event = {'id': '1', 'name': 'run_command', 'args': {'command': 'dir'},
                 'conversation_id': 'c', 'task_id': 't'}
        with create_pipe_input() as inp:
            inp.send_text(data)
            return approvals.ask_confirm(event, input=inp, output=DummyOutput())

    def test_confirm_keys_map_to_answers(self):
        self.assertEqual(self._ask('y'), 'yes')
        self.assertEqual(self._ask('a'), 'conversation')
        self.assertEqual(self._ask('n'), 'no')
        self.assertEqual(self._ask('\x1b'), 'no')


class RendererTests(unittest.TestCase):
    def test_renderer_collapses_thinking_and_formats_tools(self):
        console = Console(record=True, width=100, file=io.StringIO())
        r = Renderer(console)
        r.thought('hmm')
        r.text_delta('Hello')
        r.tool_start('file_ops', 'write a.txt')
        r.tool_result('file_ops', 'write a.txt', 'ok', 1.2)
        out = console.export_text()
        self.assertIn('thought for', out)
        self.assertIn('Hello', out)
        self.assertIn('✓ file_ops', out)

    def test_status_line_contents(self):
        r = Renderer(Console(file=io.StringIO()))
        line = r.status_line({'model': 'm', 'effort': 'high', 'permission': 'ask',
                              'ctx_used': 10, 'ctx_max': 100, 'rate': 12.5, 'queue': 0})
        for part in ('m', 'high', 'ask', '10/100', '12.5', ' · '):
            self.assertIn(part, line)
        self.assertNotIn('\n', line)
        self.assertIn('—', r.status_line({}))


# --- Part 7b: dispatch, REPL and carry-overs ---------------------------------

import hashlib
import threading
import time
from unittest import mock

from prompt_toolkit import PromptSession
from prompt_toolkit.application.current import get_app
from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.document import Document
from prompt_toolkit.history import InMemoryHistory

from App.cli import repl
from App.cli.args import Options
from App.cli.session_types import TurnResult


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
            self.assertIn('full_access', out)
            commands.dispatch('/permissions full_access', self.ctx)
            self.assertEqual(self.session.permission, 'full_access')
            out = commands.dispatch('/permissions everything', self.ctx).output
            self.assertIn('Unknown permission level', out)
            self.assertEqual(self.session.permission, 'full_access')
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
            res = commands.run_shell('ping -n 30 127.0.0.1', d, timeout=1)
            self.assertEqual(res.code, 124)
            self.assertIn('timed out', res.output)
            self.assertLess(time.monotonic() - start, 15)

    def test_run_shell_decodes_oem_output(self):
        import ctypes
        cp = ctypes.windll.kernel32.GetOEMCP()
        self.assertEqual(commands.decode_output('ação ✓'.encode('utf-8')), 'ação ✓')
        raw = b'caf\x82\r\nnext'
        with mock.patch.object(commands, '_console_code_page', return_value=0):
            self.assertEqual(commands.decode_output(raw), raw.decode(f'cp{cp}', 'replace').replace('\r\n', '\n'))


class KeyBindingTests(unittest.TestCase):
    def _prompt(self, data, busy=False, events=None):
        events = events if events is not None else []
        kb = keys.bindings(is_busy=lambda: busy,
                           on_interrupt=lambda: (events.append('interrupt'), get_app().exit(result='<int>')),
                           on_exit=lambda: (events.append('exit'), get_app().exit(result='<exit>')),
                           on_toggle_thinking=lambda: events.append('thinking'),
                           on_expand_tool=lambda: events.append('expand'))
        with create_pipe_input() as inp:
            inp.send_text(data)
            ps = PromptSession(input=inp, output=DummyOutput(), key_bindings=kb)
            ps.app.ttimeoutlen = ps.app.timeoutlen = 0.05
            return ps.prompt('> ')

    def test_enter_submits_and_ctrl_j_inserts_newline(self):
        self.assertEqual(self._prompt('hello\r'), 'hello')
        self.assertEqual(self._prompt('a\nb\r'), 'a\nb')
        self.assertEqual(self._prompt('a\x1b\rb\r'), 'a\nb')

    def test_double_ctrl_c_on_empty_buffer_exits(self):
        events = []
        self.assertEqual(self._prompt('\x03\x03', events=events), '<exit>')
        self.assertEqual(events, ['exit'])
        self.assertEqual(self._prompt('\x04'), '<exit>')

    def test_busy_escape_interrupts(self):
        events = []
        self.assertEqual(self._prompt('\x1b', busy=True, events=events), '<int>')
        self.assertEqual(events, ['interrupt'])
        self.assertEqual(self._prompt('\x03', busy=True), '<int>')

    def test_toggle_keys(self):
        events = []
        self.assertEqual(self._prompt('\x14\x0fx\r', events=events), 'x')
        self.assertEqual(events, ['thinking', 'expand'])


class MenuTests(unittest.TestCase):
    def _menu(self, data, event):
        with create_pipe_input() as inp:
            inp.send_text(data)
            return approvals.ask_menu(event, input=inp, output=DummyOutput())

    def test_menu_enter_escape_and_custom(self):
        event = {'question': 'Pick a colour', 'options': ['red', {'label': 'green'}]}
        self.assertEqual(self._menu('\r', event), 'red')
        self.assertEqual(self._menu('\x1b[B\r', event), 'green')
        self.assertIsNone(self._menu('\x1b', event))
        custom = {'question': 'Name?', 'options': ['a'], 'allow_custom': True}
        self.assertEqual(self._menu('\x1b[B\rhello world\r', custom), 'hello world')


class ReplTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def run_repl(self, session, text, options=None, feed=None, **kw):
        """Run the REPL on a pipe; ``feed(inp)`` may send more input from this thread while it runs."""
        out = {}
        console = Console(file=io.StringIO(), width=120, color_system=None)
        with create_pipe_input() as inp:
            inp.send_text(text)
            runner = threading.Thread(target=lambda: out.__setitem__('code', repl.run(
                session, options or Options(), input=inp, output=DummyOutput(), console=console,
                history=InMemoryHistory(), **kw)), daemon=True)
            runner.start()
            if feed:
                feed(inp)
            runner.join(20)
        self.assertFalse(runner.is_alive(), 'REPL did not finish')
        return out.get('code'), console.file.getvalue()

    def test_history_path_and_banner(self):
        folder = r'C:\Some\Folder'
        digest = hashlib.sha1(os.path.normcase(folder).encode('utf-8')).hexdigest()
        from tools.toolkit_support import DATA_DIR
        self.assertEqual(repl.history_path(folder), DATA_DIR / 'cli-history' / f'{digest}.txt')
        s = FakeSession(folder)
        self.assertEqual(repl.banner(s, 'qwen3-8b'), f'Verna · qwen3-8b · {folder} · engine: this terminal')
        s.connection = FakeConnection('desktop')
        self.assertTrue(repl.banner(s, 'm').endswith('engine: desktop'))

    def test_prompt_session_escape_is_fast(self):
        with create_pipe_input() as inp:
            ps = repl.build_prompt_session(input=inp, output=DummyOutput(), history=InMemoryHistory(),
                                           completer=None, key_bindings=None, toolbar=lambda: '')
            self.assertLessEqual(ps.app.ttimeoutlen, 0.1)
            self.assertLessEqual(ps.app.timeoutlen, 0.1)

    def test_completer_commands_names_and_paths(self):
        os.makedirs(os.path.join(self.dir.name, 'src'))
        open(os.path.join(self.dir.name, 'src', 'app.py'), 'w').close()
        comp = repl.VernaCompleter(self.dir.name, lambda: {'skills': ['review-code'], 'tools': ['file_ops']})

        def texts(line):
            return [(c.text, c.display_text) for c in comp.get_completions(Document(line), CompleteEvent())]

        self.assertIn('/model', [t for t, _ in texts('/mo')])
        self.assertIn('@review-code', [t for t, _ in texts('ask @rev')])
        self.assertIn('@file_ops', [t for t, _ in texts('@fi')])
        self.assertIn('review-code', [t for t, _ in texts('/skill re')])
        self.assertIn('review-code', [t for t, _ in texts('/skill off re')])
        self.assertTrue(any('app.py' in d for _, d in texts('look at @src/a')))
        self.assertTrue(any('app.py' in d for _, d in texts('cat src/a')))

    def test_repl_sends_message_and_exits(self):
        s = FakeSession(self.dir.name)
        code, out = self.run_repl(s, 'hello\r/exit\r')
        self.assertEqual(code, 0)
        self.assertEqual(s.turns, [('hello', (), False)])
        self.assertIn('Verna · qwen3-8b', out)

    def test_repl_initial_prompt_and_auto(self):
        s = FakeSession(self.dir.name)
        self.run_repl(s, '/auto do the thing\r/exit\r', options=Options(prompt='start', autonomous=True))
        self.assertEqual(s.turns, [('start', (), True), ('do the thing', (), True)])

    def test_resume_flag_without_id_opens_picker(self):
        s = FakeSession(self.dir.name)
        s.conversation_id = None
        with mock.patch.object(repl.approvals, 'ask_menu', lambda event, **kw: event['options'][1]):
            self.run_repl(s, '/exit\r', options=Options(resume=True))
        self.assertEqual(s.conversation_id, 9)

    def test_repl_streams_events_and_tracks_context(self):
        def script(session, text, on_event, on_confirm, on_menu):
            for chunk in ('Hel', 'lo\nWor', 'ld'):
                on_event({'kind': 'text', 'data': {'kind': 'delta', 'text': chunk}})
            on_event({'kind': 'tool', 'data': {'name': 'file_ops', 'done': False, 'detail': 'read a.py'}})
            on_event({'kind': 'tool', 'data': {'name': 'file_ops', 'done': True, 'detail': 'read a.py'}})
            on_event({'kind': 'text', 'data': {'kind': 'context', 'used': 100, 'maximum': 1000, 'rate': 9.5}})
            return TurnResult('Hello\nWorld', 'completed')

        s = FakeSession(self.dir.name, script=script)
        code, out = self.run_repl(s, 'hi\r/context\r/exit\r')
        self.assertIn('Hello\nWorld', out)
        self.assertIn('✓ file_ops', out)
        self.assertIn('100 / 1000', out)

    def test_repl_shell_output_prefixes_next_message_and_mentions_attach(self):
        open(os.path.join(self.dir.name, 'a.py'), 'w').close()
        s = FakeSession(self.dir.name)
        code, out = self.run_repl(s, '!echo hi\rlook at @a.py\r/exit\r')
        self.assertEqual(len(s.turns), 1)
        text, attachments, _ = s.turns[0]
        self.assertTrue(text.startswith('[Output of !echo hi (exit 0)]\nhi'), text)
        self.assertTrue(text.endswith('look at'), text)
        self.assertEqual(attachments, (os.path.join(os.path.abspath(self.dir.name), 'a.py'),))
        self.assertIn('hi', out)

    def test_repl_runs_approvals_on_main_thread(self):
        seen = {}

        def script(session, text, on_event, on_confirm, on_menu):
            seen['confirm'] = on_confirm({'id': '1', 'name': 'run_command', 'args': {'command': 'dir'}})
            seen['menu'] = on_menu({'id': '2', 'question': 'Which?', 'options': ['a', 'b']})
            seen['turn_thread'] = threading.current_thread()
            return TurnResult('ok', 'completed')

        threads = []

        def fake_confirm(event, **kw):
            threads.append(threading.current_thread())
            return 'conversation'

        def fake_menu(event, **kw):
            threads.append(threading.current_thread())
            return 'b'

        s = FakeSession(self.dir.name, script=script)
        with mock.patch.object(repl.approvals, 'ask_confirm', fake_confirm), \
                mock.patch.object(repl.approvals, 'ask_menu', fake_menu):
            self.run_repl(s, 'go\r/exit\r')
        self.assertEqual({k: seen[k] for k in ('confirm', 'menu')}, {'confirm': 'conversation', 'menu': 'b'})
        self.assertEqual(len(threads), 2)
        self.assertIs(threads[0], threads[1])
        self.assertIsNot(threads[0], seen['turn_thread'])

    def test_repl_reconnects_when_session_lost(self):
        def lose(session, text, on_event, on_confirm, on_menu):
            session.lost = True
            return TurnResult('partial', 'interrupted')

        first = FakeSession(self.dir.name, script=lose)
        second = FakeSession(self.dir.name)
        new_conn = FakeConnection('cli', owned=(object(), FakeHost(1)))
        made = []

        def connect(folder):
            made.append(folder)
            return new_conn

        def factory(conn, folder, options):
            made.append((conn, folder, options.resume))
            return second

        first.permission, first.effort = 'full_access', 'high'
        code, out = self.run_repl(first, 'a\rb\r/exit\r', connect=connect, session_factory=factory)
        self.assertEqual(code, 0)
        self.assertEqual([t[0] for t in first.turns], ['a'])
        self.assertEqual([t[0] for t in second.turns], ['b'])
        self.assertEqual(made, [self.dir.name, (new_conn, self.dir.name, '5')])
        self.assertEqual((second.permission, second.effort), ('full_access', 'high'))
        self.assertIn('Reconnecting', out)
        self.assertTrue(new_conn.closed)

    def test_owner_exit_asks_when_other_terminals_attached(self):
        s = FakeSession(self.dir.name, FakeConnection('cli', owned=(object(), FakeHost(3))))
        code, out = self.run_repl(s, '/exit\rn\rhello\r/exit\ry\r')
        self.assertEqual(code, 0)
        self.assertEqual([t[0] for t in s.turns], ['hello'])
        self.assertIn('2 other terminals are using this engine.', out)

    def test_escape_cancels_running_turn_through_session(self):
        started = threading.Event()
        release = threading.Event()

        def slow(session, text, on_event, on_confirm, on_menu):
            started.set()
            release.wait(5)
            return TurnResult('', 'cancelled')

        s = FakeSession(self.dir.name, script=slow)
        s.on_cancel = release.set

        def feed(inp):
            started.wait(5)
            time.sleep(0.3)
            inp.send_text('\x1b')
            release.wait(5)
            time.sleep(0.3)
            inp.send_text('/exit\r')

        code, out = self.run_repl(s, 'go\r', feed=feed)
        self.assertEqual(s.cancels, 1)
        self.assertEqual(s.client.calls.count(('cancel',)), 0)  # Never around Session's bookkeeping.
        self.assertEqual(code, 0)
        self.assertIn('Interrupted.', out)

    def test_second_escape_asks_session_to_stop_waiting(self):
        started = threading.Event()
        release = threading.Event()

        def slow(session, text, on_event, on_confirm, on_menu):
            started.set()
            release.wait(5)
            return TurnResult('', 'cancelled')

        s = FakeSession(self.dir.name, script=slow)
        s.on_cancel = lambda: s.cancels >= 2 and release.set()

        def feed(inp):
            started.wait(5)
            time.sleep(0.3)
            inp.send_text('\x1b')
            time.sleep(0.3)
            inp.send_text('\x1b')
            release.wait(5)
            time.sleep(0.3)
            inp.send_text('/exit\r')

        code, _ = self.run_repl(s, 'go\r', feed=feed)
        self.assertEqual((code, s.cancels), (0, 2))

    def test_reconnect_closes_lost_session(self):
        def lose(session, text, on_event, on_confirm, on_menu):
            session.lost = True
            return TurnResult('', 'interrupted')

        first = FakeSession(self.dir.name, script=lose)
        second = FakeSession(self.dir.name)
        code, _ = self.run_repl(first, 'a\rb\r/exit\r', connect=lambda folder: FakeConnection('cli'),
                                session_factory=lambda conn, folder, options: second)
        self.assertEqual(code, 0)
        self.assertTrue(first.closed)
        self.assertTrue(second.closed)  # The REPL closes the sessions it built; the caller closes its own.

    def test_reconnect_reports_constructor_errors(self):
        def lose(session, text, on_event, on_confirm, on_menu):
            session.lost = True
            return TurnResult('', 'interrupted')

        for error in (TypeError('bad options'), KeyError('client_id')):
            first = FakeSession(self.dir.name, script=lose)

            def factory(conn, folder, options, error=error):
                raise error

            code, out = self.run_repl(first, 'a\r', connect=lambda folder: FakeConnection('cli'),
                                      session_factory=factory)
            self.assertEqual(code, 1)
            self.assertIn('Could not reconnect:', out)

    def test_reconnect_options_match_real_session(self):
        from App.cli.session import Session
        made = []

        class Client:
            conversation_id = None

            def open_session(self, folder, conversation_id=None, continue_latest=False):
                made.append((folder, conversation_id, continue_latest))

            def events(self, after=0):
                return iter(())

            def close_events(self):
                pass

        def lose(session, text, on_event, on_confirm, on_menu):
            session.lost = True
            return TurnResult('', 'interrupted')

        first = FakeSession(self.dir.name, script=lose)
        first.permission, first.effort = 'read_only', 'high'
        conn = FakeConnection('cli')
        conn.client = Client()
        sessions = []

        def factory(connection, folder, options):
            sessions.append(repl._default_session_factory(connection, folder, options))
            return sessions[-1]

        with mock.patch('tools.permissions.get_level', return_value='ask'):
            code, out = self.run_repl(first, 'a\r/exit\r', connect=lambda folder: conn, session_factory=factory,
                          options=Options(prompt=None, model='qwen', continue_latest=True))
        self.assertEqual(code, 0, out)
        self.assertIsInstance(sessions[0], Session)
        self.assertEqual(made[0], (self.dir.name, 5, False))
        self.assertEqual((sessions[0].permission, sessions[0].effort), ('read_only', 'high'))

    def test_command_error_is_reported_and_repl_goes_on(self):
        s = FakeSession(self.dir.name)
        broken = mock.Mock(side_effect=ValueError('broken tool list'))
        with mock.patch.dict(commands.COMMANDS, {'tools': broken}):
            code, out = self.run_repl(s, '/tools\rhello\r/exit\r')
        self.assertEqual(code, 0)
        self.assertIn('broken tool list', out)
        self.assertEqual([t[0] for t in s.turns], ['hello'])

    def test_idle_model_events_refresh_status(self):
        s = FakeSession(self.dir.name)
        r = repl.Repl(s, Options(), input=None, output=DummyOutput(), console=Console(file=io.StringIO()),
                      history=InMemoryHistory())
        s.idle = [{'kind': 'progress', 'data': {'text': 'late'}},
                  {'kind': 'model', 'data': {'path': r'C:\models\gemma-3-12b.gguf', 'unloaded': False}}]
        r.apply_idle_events()
        self.assertIn('gemma-3-12b', r.toolbar())
        s.idle = [{'kind': 'model', 'data': {'path': None, 'unloaded': True}}]
        r.turn_done.clear()  # During a turn the events belong to run_turn.
        r.apply_idle_events()
        self.assertIn('gemma-3-12b', r.state['model'])
        r.turn_done.set()
        r.apply_idle_events()
        self.assertEqual(r.state['model'], 'no model')


class ReplCarryOverTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.session = FakeSession(self.dir.name)
        self.repl = repl.Repl(self.session, Options(), input=None, output=DummyOutput(),
                              console=Console(file=io.StringIO(), width=120), history=InMemoryHistory())

    def _answer(self, fn):
        import concurrent.futures
        future = concurrent.futures.Future()
        self.repl.requests.append((fn, {'question': 'q', 'options': ['a']}, future))
        self.repl._process_requests()
        return future.result(1)

    def test_raising_prompts_answer_cancel_and_no(self):
        with mock.patch.object(repl.approvals, 'ask_menu', side_effect=RuntimeError('boom')), \
                mock.patch.object(repl.approvals, 'ask_confirm', side_effect=RuntimeError('boom')):
            self.assertIsNone(self._answer(self.repl._menu))
            self.assertEqual(self._answer(self.repl._confirm), 'no')

    def test_command_name_splits_on_any_whitespace(self):
        ctx = make_ctx(self.session)
        res = commands.dispatch('/auto\nfix x', ctx)
        self.assertEqual((res.send, res.autonomous), ('fix x', True))
        commands.dispatch('/model\tgemma', ctx)
        self.assertIn(('set_model', r'C:\models\gemma-3-12b.gguf'), self.session.client.calls)
        self.assertIsNone(commands.dispatch('/skill\treview-code', ctx))

    def test_shown_thinking_is_written_in_whole_lines(self):
        writes = []
        real = self.repl.renderer.thought
        self.repl.renderer.thought = lambda s: (writes.append(s), real(s))
        self.repl.toggle_thinking()
        for chunk in ('Let me ', 'look.\nThe file', ' is small'):
            self.repl.on_event({'kind': 'thought', 'data': {'text': chunk}})
        self.repl.on_event({'kind': 'text', 'data': {'kind': 'delta', 'text': 'Done.\n'}})
        shown = [w for w in writes if w]
        self.assertTrue(all(w.endswith('\n') for w in shown), shown)
        self.assertEqual(''.join(shown), 'Let me look.\nThe file is small\n')
        out = self.repl.console.file.getvalue()
        self.assertLess(out.index('The file is small'), out.index('Done.'))


if __name__ == '__main__':
    unittest.main()

