"""Verna's harness and terminal app on Linux: llama.cpp runtime, shell, terminal mode, setup."""
import io
import json
import os
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from App import harness

POSIX = os.name != 'nt'

FAKE_SERVER = '''#!{python}
"""Answers what the runtime driver asks before handing out a runner: /health and /props."""
import http.server, json, sys
args = sys.argv[1:]
opt = lambda name: args[args.index(name) + 1]
port, alias, ctx = int(opt('--port')), opt('--alias'), int(opt('-c'))
class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        body = {{'status': 'ok'}} if self.path == '/health' else {{
            'model_alias': alias, 'default_generation_settings': {{'n_ctx': (ctx + 255) // 256 * 256}}}}
        data = json.dumps(body).encode()
        self.send_response(200); self.send_header('Content-Length', str(len(data))); self.end_headers()
        self.wfile.write(data)
http.server.ThreadingHTTPServer(('127.0.0.1', port), Handler).serve_forever()
'''


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:  # A killed child of this process stays a zombie until reaped: not running.
        with open(f'/proc/{pid}/stat', encoding='ascii') as stat:
            return stat.read().split(') ')[-1][0] != 'Z'
    except OSError:
        return True


class HarnessRuleTests(unittest.TestCase):
    def test_the_windows_shell_rule_is_still_in_verna_md(self):
        # for_platform replaces it word for word; an edited line would silently stay on Linux.
        self.assertIn(harness.WINDOWS_SHELL_RULE, harness.HARNESS_PATH.read_text(encoding='utf-8'))

    def test_the_shell_rule_follows_the_host(self):
        text = harness.HARNESS_PATH.read_text(encoding='utf-8')
        self.assertEqual(harness.for_platform(text, windows=True), text)
        posix = harness.for_platform(text, windows=False)
        self.assertNotIn('PowerShell', posix)
        self.assertIn(harness.POSIX_SHELL_RULE, posix)
        self.assertEqual(len(posix.splitlines()), len(text.splitlines()))


class SetupOptionTests(unittest.TestCase):
    def test_options_map_to_factory_fields(self):
        from App.cli import setup
        ns = setup.build_parser().parse_args(['--setup', '--server', '~/bin/llama-server', '--backend', '',
                                              '--model', 'm.gguf', '--context', '16384', '--port', '20000'])
        self.assertEqual(setup.changes(ns), {'executable': os.path.expanduser('~/bin/llama-server'), 'backend': '',
                                             'model': 'm.gguf', 'context': 16384, 'port': 20000})
        self.assertEqual(setup.changes(setup.build_parser().parse_args(['--setup'])), {})

    def test_setup_is_parsed_by_its_own_parser(self):
        from App.cli import args
        options = args.parse(['--setup', '--model', '/models/a.gguf'])
        self.assertEqual(options.setup_args, ['--setup', '--model', '/models/a.gguf'])
        self.assertIsNone(args.parse(['hello']).setup_args)


@unittest.skipUnless(POSIX, 'Linux/POSIX host')
class PosixRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__('shutil').rmtree(self.folder, ignore_errors=True))
        from tests.test_model_library import gguf
        from tools.llamacpp_backend import settings
        self.server = self.folder / 'llama-server'
        self.server.write_text(FAKE_SERVER.format(python=sys.executable), encoding='utf-8')
        self.server.chmod(0o755)
        model = self.folder / 'chat.gguf'
        gguf(model)
        self.config = settings.migrate({
            'host': '127.0.0.1', 'port': free_port(), 'artifact_workspace': str(self.folder),
            'executable': str(self.server), 'executable_sha256': settings.file_hash(self.server),
            'runtime': {'prompt_snapshots': 0},
            'profiles': {'chat': {'model': str(model), 'model_sha256': settings.file_hash(model),
                                  'alias': 'chat', 'architecture': 'qwen2'}}})

    def driver(self):
        from tools.llamacpp_backend.runtime_supervisor import RuntimeDriver
        return RuntimeDriver(self.config, root=self.folder / 'runs')

    def test_a_runner_without_backend_library_starts_in_its_own_group_and_stops(self):
        driver = self.driver()
        runtime = driver.start((2048, 0), lambda: None)
        pid = runtime['process'].pid
        try:
            driver.wait_ready(runtime, lambda: None)
            self.assertEqual(os.getpgid(pid), pid)
            self.assertEqual(driver.descriptor(runtime)['runner_pid'], pid)
            self.assertIn(str(pid), json.loads((self.folder / 'runs/owned-runners.json').read_text()))
        finally:
            driver.stop(runtime)
        self.assertFalse(alive(pid))
        self.assertFalse((self.folder / 'runs/owned-runners.json').exists())

    def test_the_next_controller_reaps_a_runner_left_by_a_crash(self):
        crashed = self.driver()
        runtime = crashed.start((2048, 0), lambda: None)
        crashed.wait_ready(runtime, lambda: None)
        self.addCleanup(runtime['log'].close)
        pid = runtime['process'].pid
        successor = self.driver()  # Same runtime folder; the crashed one never released anything.
        guard = successor.acquire_guard(lambda: None)
        try:
            runtime['process'].wait(timeout=5)
            self.assertFalse(alive(pid))
            restarted = successor.start((2048, 0), lambda: None)  # The port is free again.
            successor.wait_ready(restarted, lambda: None)
            successor.stop(restarted)
        finally:
            successor.release_guard(guard)

    def test_a_second_controller_cannot_take_the_guard(self):
        first, second = self.driver(), self.driver()
        guard = first.acquire_guard(lambda: None)
        try:
            with self.assertRaisesRegex(RuntimeError, 'Another runtime controller'):
                second.acquire_guard(lambda: None)
        finally:
            first.release_guard(guard)
        second.release_guard(second.acquire_guard(lambda: None))

    def test_port_probe_ignores_closed_connections_but_not_a_listener(self):
        from tools.llamacpp_backend.runtime_supervisor import port_free
        listener = socket.socket()
        # llama-server (cpp-httplib) listens with SO_REUSEADDR; Linux lets the probe share the
        # port with leftover connections only when their listener did too.
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(('127.0.0.1', 0))
        listener.listen()
        port = listener.getsockname()[1]
        client = socket.create_connection(('127.0.0.1', port))
        accepted, _ = listener.accept()
        with self.assertRaises(OSError):
            port_free('127.0.0.1', port)
        accepted.close()  # The server side closes first: its end waits in TIME_WAIT.
        time.sleep(.05)
        client.close()
        listener.close()
        port_free('127.0.0.1', port)

    def test_library_folders_go_first_on_ld_library_path(self):
        from tools.llamacpp_backend.runtime_supervisor import library_env
        self.assertEqual(library_env({'LD_LIBRARY_PATH': '/usr/lib/x'}, ['/opt/llama'])['LD_LIBRARY_PATH'],
                         '/opt/llama' + os.pathsep + '/usr/lib/x')
        self.assertEqual(library_env({}, ['/opt/llama'])['LD_LIBRARY_PATH'], '/opt/llama')

    def test_setup_saves_server_and_model_without_a_backend_library(self):
        from App.cli import setup
        from tools.llamacpp_backend import factory
        model = self.folder / 'models/chat.gguf'
        model.parent.mkdir()
        __import__('shutil').copy(self.config['profiles']['chat']['model'], model)
        path = self.folder / 'llamacpp.json'
        out = io.StringIO()
        with patch.dict(os.environ, {'VERNA_LLAMACPP_CONFIG': str(path)}), \
                patch.object(factory, '_config', None), patch.object(factory, '_manager', None), \
                patch.object(factory, '_embedding_manager', None), patch.object(factory, '_clients', []):
            code = setup.run(['--setup', '--server', str(self.server), '--model', str(model),
                              '--port', str(self.config['port'])], out)
            saved = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(code, 0, out.getvalue())
        self.assertIn('Ready', out.getvalue())
        self.assertEqual(saved['executable'], str(self.server))
        self.assertEqual(saved['profiles']['chat']['model'], str(model.resolve()))
        self.assertNotIn('backend', saved)
        self.assertEqual(saved['models_directory'], str(model.parent.resolve()))

    def test_choosing_a_rebuilt_server_again_pins_its_new_hash(self):
        from App.cli import setup
        from tools.llamacpp_backend import factory, settings
        path = self.folder / 'llamacpp.json'
        out = io.StringIO()
        with patch.dict(os.environ, {'VERNA_LLAMACPP_CONFIG': str(path)}), \
                patch.object(factory, '_config', None), patch.object(factory, '_manager', None), \
                patch.object(factory, '_embedding_manager', None), patch.object(factory, '_clients', []):
            model = self.config['profiles']['chat']['model']
            self.assertEqual(setup.run(['--setup', '--server', str(self.server), '--model', model], out), 0,
                             out.getvalue())
            with self.server.open('a', encoding='utf-8') as rebuilt:
                rebuilt.write('# rebuilt in place\n')
            self.assertEqual(setup.run(['--setup', '--server', str(self.server)], out), 0, out.getvalue())
            saved = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(saved['executable_sha256'], settings.file_hash(self.server))


@unittest.skipUnless(POSIX, 'Linux/POSIX host')
class PosixShellTests(unittest.TestCase):
    def test_auto_shell_is_bash_and_runs_bash_syntax(self):
        from tools import run_command, tool_result
        self.assertEqual(Path(run_command.shell_argv('true')[0]).name, run_command.posix_shell())
        with tempfile.TemporaryDirectory() as folder:
            report = tool_result.normalize(run_command.run({'command': 'echo one && [[ 1 == 1 ]] && echo two',
                                                            'cwd': folder}))
        self.assertEqual(report['data']['stdout'], 'one\ntwo\n')

    def test_presets_use_linux_programs(self):
        from tools import run_command
        self.assertEqual(run_command.COMMANDS['list_processes'][0], 'ps')
        self.assertEqual(run_command.COMMANDS['ip_config'][0], 'ip')

    def test_tty_commands_get_a_terminal_input_and_a_clean_end(self):
        from tools import process_session, run_command, tool_result
        with tempfile.TemporaryDirectory() as folder:
            probe = ('import os, sys; print(sys.stdout.isatty(), os.get_terminal_size().columns); '
                     'print("got", input())')
            started = tool_result.normalize(run_command.run({
                'argv': [sys.executable, '-c', probe], 'cwd': folder, 'tty': True, 'cols': 90,
                'yield_time_ms': 300}))['data']
            self.assertTrue(started['running'], started)
            done = tool_result.normalize(process_session.run({
                'action': 'write', 'session_id': started['session_id'], 'stdin': 'hello\n',
                'yield_time_ms': 3000}))['data']
        self.assertEqual(done['exit_code'], 0, done)
        self.assertIn('True 90', started['stdout'] + done['stdout'])
        self.assertIn('got hello', done['stdout'])
        self.assertIsNone(done.get('error'))

    def test_python_and_python3_name_the_same_command(self):
        from tools import run_command, tool_result
        self.assertTrue(run_command._same_command('python -c "x"', ['/usr/bin/python3.13', '-c', 'x']))
        self.assertFalse(run_command._same_command('python -c "x"', ['/usr/bin/pythonista', '-c', 'x']))
        with tempfile.TemporaryDirectory() as folder:
            report = tool_result.normalize(run_command.run({'command': 'python -c "print(6 * 7)"', 'cwd': folder,
                                                            'argv': [sys.executable, '-c', 'print(6 * 7)']}))
        self.assertIn('42', report['data']['stdout'])


@unittest.skipUnless(POSIX, 'Linux/POSIX host')
class PosixTerminalAppTests(unittest.TestCase):
    def test_install_path_links_the_launcher_once_and_never_replaces_a_file(self):
        from App.cli import install
        launcher = Path(__file__).resolve().parent.parent / 'bin' / 'verna'
        self.assertTrue(os.access(launcher, os.X_OK))
        with tempfile.TemporaryDirectory() as folder:
            self.assertTrue(install.link_into_user_bin(str(launcher), folder))
            self.assertEqual((Path(folder) / 'verna').resolve(), launcher)
            self.assertFalse(install.link_into_user_bin(str(launcher), folder))
            (Path(folder) / 'verna').unlink()
            (Path(folder) / 'verna').write_text('mine')
            with self.assertRaises(FileExistsError):
                install.link_into_user_bin(str(launcher), folder)
            self.assertEqual((Path(folder) / 'verna').read_text(), 'mine')

    def test_linux_system_folders_are_never_a_trusted_project(self):
        from App import cli_sessions
        for folder in ('/', '/etc', '/usr/local/src', '/var/www/site', '/opt/tool'):
            self.assertIsNone(cli_sessions.trusted_folder(folder), folder)
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNotNone(cli_sessions.trusted_folder(folder))

    def test_output_paths_reported_in_text_are_found(self):
        import re

        from App.core_outcomes import OUTPUT_PATH_IN_TEXT
        self.assertEqual(re.findall(OUTPUT_PATH_IN_TEXT, 'Chart saved at /tmp/out/chart one.png\nDone'),
                         ['/tmp/out/chart one.png'])
        self.assertEqual(re.findall(OUTPUT_PATH_IN_TEXT, 'from https://example.com/a and ./rel/b'), [])

    def test_hangup_and_terminate_unwind_so_cleanup_runs(self):
        import signal
        import subprocess
        root = Path(__file__).resolve().parent.parent
        script = ('import os, signal, sys; sys.path.insert(0, %r); sys.path.insert(0, %r)\n'
                  'from App import verna_cli\n'
                  'verna_cli._exit_cleanly_on_signals()\n'
                  'try:\n'
                  '    os.kill(os.getpid(), signal.SIG%%s); signal.pause()\n'
                  'finally:\n'
                  '    print("cleaned up", flush=True)\n') % (str(root), str(root / 'App'))
        for name in ('HUP', 'TERM'):
            done = subprocess.run([sys.executable, '-c', script % name], capture_output=True, text=True,
                                  timeout=60, stdin=subprocess.DEVNULL)
            self.assertEqual(done.returncode, 128 + getattr(signal, 'SIG' + name), done.stderr)
            self.assertIn('cleaned up', done.stdout)

    def test_replay_help_gives_a_crontab_line(self):
        from App.cli import args
        self.assertIn('crontab -e', args.replay_epilog())
        self.assertIn(str(Path('bin') / 'verna') + '" --replay', args.replay_epilog())


from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)
isolate_module(globals())
