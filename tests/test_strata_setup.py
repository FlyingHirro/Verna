"""`verna --setup` for Strata: options, checks, status, and a real start/stop through a stand-in CLI."""
import io
import json
import os
import signal
import socket
import sys
import tempfile
import time
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import patch

from App.cli import setup
from tools import inference_backend

POSIX = os.name != 'nt'

# The Strata CLI's machine-readable surface that Verna uses (tools/strata_backend/cli.py).
FAKE_CLI = r'''#!{python}
import json, os, signal, subprocess, sys, time
home = os.environ['FAKE_STRATA_HOME']
state = os.path.join(home, 'state.json')
def load():
    try:
        return json.load(open(state))
    except (OSError, ValueError):
        return {{}}
a = sys.argv[1:]
open(os.path.join(home, 'calls.log'), 'a').write(' '.join(a) + '\n')
PRESETS = [{{'name': 'Office', 'model': 'qwen3-8b-q4', 'context': 32768}},
           {{'name': 'Long Context', 'model': 'qwen3-8b-q4', 'context': 131072}}]
if a[:2] == ['launch', '--list-presets']:
    print(json.dumps({{'ok': True, 'presets': PRESETS}}))
elif a[:2] == ['launch', '--status']:
    d = load()
    rows = [{{'name': d['name'], 'state': 'ready', 'url': d['url']}}] if d.get('pid') else []
    print(json.dumps({{'ok': True, 'running': rows}}))
elif a[:2] == ['launch', '--show-key']:
    print('secret-key')
elif a[:2] == ['launch', '--stop']:
    d = load()
    if d.get('pid'):
        os.kill(d['pid'], signal.SIGTERM)
    json.dump({{}}, open(state, 'w'))
    print('Stopped.')
elif a[:2] == ['launch', '--preset']:
    if os.environ.get('FAKE_STRATA_HANG'):
        child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        open(os.path.join(home, 'child.pid'), 'w').write(str(child.pid))
        time.sleep(60)
    port = int(os.environ['FAKE_STRATA_PORT'])
    engine = subprocess.Popen([sys.executable, os.path.join(home, 'engine.py'), str(port)],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    json.dump({{'pid': engine.pid, 'name': a[2].lower().replace(' ', '-'), 'url': 'http://127.0.0.1:%d' % port}},
              open(state, 'w'))
    print(json.dumps({{'ok': True, 'urls': ['http://127.0.0.1:%d/v1' % port]}}))
else:
    print(json.dumps({{'ok': False, 'error': 'unknown: ' + ' '.join(a)}}))
    sys.exit(2)
'''

FAKE_ENGINE = r'''import http.server, json, sys
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_GET(self):
        if self.headers.get('Authorization') != 'Bearer secret-key':
            self.send_response(401); self.end_headers(); return
        body = {'/v1/models': {'data': [{'id': 'qwen3-8b'}]},
                '/props': {'model_alias': 'qwen3-8b', 'default_generation_settings': {'n_ctx': 32768}}}.get(self.path)
        if body is None:
            self.send_response(404); self.end_headers(); return
        data = json.dumps(body).encode()
        self.send_response(200); self.send_header('Content-Length', str(len(data))); self.end_headers()
        self.wfile.write(data)
http.server.ThreadingHTTPServer(('127.0.0.1', int(sys.argv[1])), H).serve_forever()
'''


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def options(**given):
    values = {'strata_cli': None, 'strata_preset': None, 'strata_url': None, 'strata_key': None}
    values.update(given)
    return Namespace(**values)


class StrataOptionTests(unittest.TestCase):
    def test_strata_options_parse_beside_llamacpp_ones(self):
        ns = setup.build_parser().parse_args(['--setup', '--use', 'strata', '--strata-preset', 'Office',
                                              '--model', 'm.gguf'])
        self.assertEqual((ns.use, ns.strata_preset), ('strata', 'Office'))
        self.assertEqual(setup.changes(ns), {'model': 'm.gguf'})
        self.assertEqual(setup.strata_changes(ns), {'preset': 'Office'})

    def test_empty_values_forget_and_the_url_is_normalised(self):
        found = setup.strata_changes(options(strata_cli='', strata_preset=' ', strata_key='',
                                             strata_url='http://127.0.0.1:8080/v1/'))
        self.assertEqual(found, {'cli': None, 'preset': None, 'api_key': None, 'url': 'http://127.0.0.1:8080'})
        self.assertEqual(setup.strata_changes(options(strata_url='')), {'url': None})

    def test_only_loopback_addresses_are_accepted(self):
        for url in ('http://10.0.0.5:8080', 'https://127.0.0.1:8080', 'http://example.com'):
            with self.assertRaisesRegex(ValueError, 'only talks to Strata on this computer'):
                setup.strata_changes(options(strata_url=url))

    def test_the_key_comes_from_standard_input_never_the_command_line(self):
        self.assertEqual(setup.strata_changes(options(strata_key='-'), io.StringIO('sk-123\n')),
                         {'api_key': 'sk-123'})
        with self.assertRaisesRegex(ValueError, 'standard input'):
            setup.strata_changes(options(strata_key='sk-123'))
        with self.assertRaisesRegex(ValueError, 'no key'):
            setup.strata_changes(options(strata_key='-'), io.StringIO('\n'))

    def test_the_cli_must_be_an_existing_file(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, 'is not a file'):
                setup.strata_changes(options(strata_cli=os.path.join(folder, 'strata')))
            if POSIX:
                path = Path(folder) / 'strata'
                path.write_text('#!/bin/sh\n')
                with self.assertRaisesRegex(ValueError, 'not executable'):
                    setup.strata_changes(options(strata_cli=str(path)))
                path.chmod(0o755)
                self.assertEqual(setup.strata_changes(options(strata_cli=str(path))), {'cli': str(path)})

    def test_an_unknown_preset_names_the_saved_ones(self):
        presets = [{'name': 'Office'}, {'name': 'Long Context'}]
        setup._check_preset('Office', presets, None)
        with self.assertRaisesRegex(ValueError, 'no preset named "Nope". Saved presets: Office, Long Context'):
            setup._check_preset('Nope', presets, None)
        with self.assertRaisesRegex(ValueError, 'could not ask Strata'):
            setup._check_preset('Office', [], 'Strata não encontrado.')


@unittest.skipUnless(POSIX, 'the stand-in Strata CLI is a POSIX script')
class StrataSetupTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(self._clean)
        self.cli = self.home / 'strata'
        self.cli.write_text(FAKE_CLI.format(python=sys.executable), encoding='utf-8')
        self.cli.chmod(0o755)
        (self.home / 'engine.py').write_text(FAKE_ENGINE, encoding='utf-8')
        self.port = free_port()
        self.inference = self.home / 'inference.json'
        env = patch.dict(os.environ, {'FAKE_STRATA_HOME': str(self.home), 'FAKE_STRATA_PORT': str(self.port),
                                      'VERNA_INFERENCE_CONFIG': str(self.inference),
                                      'VERNA_LLAMACPP_CONFIG': str(self.home / 'llamacpp.json'),
                                      'NO_PROXY': '127.0.0.1', 'no_proxy': '127.0.0.1'})
        env.start()
        self.addCleanup(env.stop)
        from tools.llamacpp_backend import factory
        for name, value in (('_config', None), ('_manager', None), ('_embedding_manager', None)):
            patcher = patch.object(factory, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        live = patch.object(setup, '_live_verna', return_value=None)
        live.start()
        self.addCleanup(live.stop)

    def _clean(self):
        try:
            pid = json.loads((self.home / 'state.json').read_text()).get('pid')
            if pid:
                os.kill(pid, signal.SIGKILL)
        except (OSError, ValueError):
            pass
        __import__('shutil').rmtree(self.home, ignore_errors=True)

    def run_setup(self, *argv, stdin=None):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, 'stderr', err):
            code = setup.run(['--setup', *argv], out, stdin)
        return code, out.getvalue(), err.getvalue()

    def test_switching_to_a_preset_saves_it_and_shows_the_presets(self):
        code, out, err = self.run_setup('--use', 'strata', '--strata-cli', str(self.cli), '--strata-preset', 'Office')
        self.assertEqual(code, 0, err)
        saved = json.loads(self.inference.read_text(encoding='utf-8'))
        self.assertEqual(saved['backend'], 'strata')
        self.assertEqual(saved['strata'], {'preset': 'Office', 'cli': str(self.cli), 'url': None, 'api_key': None})
        self.assertEqual(self.inference.stat().st_mode & 0o777, 0o600)
        self.assertIn('Chat now uses Strata.', out)
        self.assertIn('* Office  (qwen3-8b-q4, 32768 tokens)', out)
        self.assertIn('Long Context', out)
        self.assertIn('Ready: Verna starts the preset with the next message.', out)
        self.assertIn('llama.cpp (embeddings for memory search only)', out)

    def test_nothing_is_saved_when_the_preset_is_unknown(self):
        self.run_setup('--strata-cli', str(self.cli))
        before = self.inference.read_text(encoding='utf-8')
        code, _out, err = self.run_setup('--use', 'strata', '--strata-preset', 'Nope')
        self.assertEqual(code, 1)
        self.assertIn('setup not saved', err)
        self.assertEqual(self.inference.read_text(encoding='utf-8'), before)
        self.assertEqual(inference_backend.name(), 'llamacpp')

    def test_a_running_verna_keeps_its_backend(self):
        self.run_setup('--strata-cli', str(self.cli))
        with patch.object(setup, '_live_verna', return_value=4242):
            code, _out, err = self.run_setup('--use', 'strata')
        self.assertEqual(code, 1)
        self.assertIn('Verna is running (pid 4242)', err)
        self.assertEqual(inference_backend.name(), 'llamacpp')

    def test_status_reports_another_running_model_as_not_ready(self):
        self.run_setup('--use', 'strata', '--strata-cli', str(self.cli), '--strata-preset', 'Office')
        from tools.strata_backend import cli
        cli.run_json(['launch', '--preset', 'Long Context'], 30, str(self.cli))
        code, out, _err = self.run_setup()
        self.assertEqual(code, 0)
        self.assertIn(f'long-context (ready) at http://127.0.0.1:{self.port}', out)
        self.assertIn('Not ready: Strata is running long-context', out)

    def test_a_manual_address_and_key_replace_the_cli(self):
        code, out, err = self.run_setup('--use', 'strata', '--strata-url', f'http://127.0.0.1:{self.port}',
                                        '--strata-key', '-', stdin=io.StringIO('secret-key\n'))
        self.assertEqual(code, 0, err)
        self.assertIn('api key    set', out)
        self.assertNotIn('secret-key', out)
        self.assertIn('Ready: Verna connects to that address', out)
        self.assertEqual(inference_backend.load_config()['strata']['api_key'], 'secret-key')
        self.assertFalse((self.home / 'calls.log').exists())  # The CLI was never asked.

    def test_the_saved_preset_starts_with_the_first_message_and_stops_with_verna(self):
        self.run_setup('--use', 'strata', '--strata-cli', str(self.cli), '--strata-preset', 'Office')
        from tools.strata_backend.lifecycle import Lifecycle
        lifecycle = Lifecycle(config_reader=inference_backend.load_config)
        connection = lifecycle.connection(start_timeout=30)
        self.assertEqual(connection['url'], f'http://127.0.0.1:{self.port}')
        self.assertTrue(connection['started_by_verna'])
        self.assertEqual(connection['api_key'], 'secret-key')
        pid = json.loads((self.home / 'state.json').read_text())['pid']
        lifecycle.stop_if_ours()
        self.assertEqual(json.loads((self.home / 'state.json').read_text()), {})
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and _running(pid):
            time.sleep(.1)
        self.assertFalse(_running(pid))

    def test_back_to_llamacpp(self):
        self.run_setup('--use', 'strata', '--strata-cli', str(self.cli), '--strata-preset', 'Office')
        code, out, _err = self.run_setup('--use', 'llamacpp')
        self.assertEqual(code, 0)
        self.assertEqual(inference_backend.name(), 'llamacpp')
        self.assertIn('Strata: not in use (verna --setup --use strata).', out)
        self.assertEqual(inference_backend.load_config()['strata']['preset'], 'Office')  # Kept for next time.

    def test_a_hung_strata_command_is_killed_with_everything_it_started(self):
        from tools.strata_backend import cli
        with patch.dict(os.environ, {'FAKE_STRATA_HANG': '1'}):
            started = time.monotonic()
            with self.assertRaisesRegex(cli.StrataError, 'não respondeu'):
                cli.run_json(['launch', '--preset', 'Office'], 2, str(self.cli))
        self.assertLess(time.monotonic() - started, 15)
        child = int((self.home / 'child.pid').read_text())
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and _running(child):
            time.sleep(.1)
        self.assertFalse(_running(child), 'the launcher\'s child outlived the timeout')


def _running(pid):
    """Alive and not a zombie (an exited process its parent has not reaped yet)."""
    import psutil
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
