"""Strata CLI wrapper. Shape tests mock the process runner; lifecycle tests run real tiny scripts."""
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.strata_backend import cli


def completed(stdout='', returncode=0, stderr=''):
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


class LocateTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)

    def tearDown(self):
        self.directory.cleanup()

    def test_locate_prefers_configured_then_localappdata(self):
        bundled = self.root / 'Programs/Strata/control/bin/strata.cmd'
        bundled.parent.mkdir(parents=True)
        bundled.write_text('')
        configured = self.root / 'mine/strata.cmd'
        configured.parent.mkdir()
        configured.write_text('')
        with patch.dict(os.environ, {'LOCALAPPDATA': str(self.root)}):
            self.assertEqual(cli.locate(str(configured)), configured)
            self.assertEqual(cli.locate(None), bundled)
            self.assertEqual(cli.locate(str(self.root / 'missing.cmd')), bundled)

    def test_locate_missing_raises_portuguese_error(self):
        with patch.dict(os.environ, {'LOCALAPPDATA': str(self.root)}), patch('shutil.which', return_value=None):
            with self.assertRaises(cli.StrataError) as caught:
                cli.locate(None)
        self.assertEqual(str(caught.exception), cli.NOT_FOUND)
        if os.name == 'nt':
            self.assertEqual(cli.NOT_FOUND, 'Strata não encontrado. Instale o Strata ou informe o caminho do strata.cmd.')
        else:  # No desktop Settings on Linux: the message names the terminal setup.
            self.assertIn('verna --setup --strata-cli', cli.NOT_FOUND)

    def test_strata_error_is_a_value_error_so_chat_reports_it(self):
        self.assertTrue(issubclass(cli.StrataError, ValueError))

    def test_command_runs_bundled_python_directly(self):
        control = self.root / 'control'
        (control / 'bin').mkdir(parents=True)
        (control / 'python').mkdir()
        for path in (control / 'bin/strata.cmd', control / 'python/python.exe', control / 'strata.py'):
            path.write_text('')
        with patch.dict(os.environ, {'PYTHONPATH': 'x', 'PYTHONHOME': 'y'}):
            command, env = cli.command(str(control / 'bin/strata.cmd'))
        self.assertEqual(command, [str(control / 'python/python.exe'), str(control / 'strata.py')])
        self.assertEqual(env['PYTHONNOUSERSITE'], '1')
        self.assertEqual(env['PYTHONUTF8'], '1')
        self.assertNotIn('PYTHONPATH', env)
        self.assertNotIn('PYTHONHOME', env)

    def test_command_falls_back_to_the_launcher(self):
        launcher = self.root / 'strata.cmd'
        launcher.write_text('')
        command, env = cli.command(str(launcher))
        self.assertEqual(command, [str(launcher)])
        self.assertEqual(env['PYTHONUTF8'], '1')


class ShapeTests(unittest.TestCase):
    def setUp(self):
        self.command = patch.object(cli, 'command', return_value=(['strata'], {}))
        self.command.start()

    def tearDown(self):
        self.command.stop()

    def test_run_json_parses_last_json_line(self):
        with patch.object(cli, '_execute', return_value=completed('progress...\n{"ok": true, "presets": []}\n')):
            self.assertEqual(cli.run_json(['launch', '--list-presets'], 30), {'ok': True, 'presets': []})

    def test_run_json_ok_false_raises_with_error_text(self):
        with patch.object(cli, '_execute', return_value=completed('{"ok": false, "error": "no such preset"}', 2)):
            with self.assertRaises(cli.StrataError) as caught:
                cli.run_json(['launch', '--preset', 'x'], 30)
        self.assertEqual(str(caught.exception), 'no such preset')

    def test_nonzero_exit_without_json_reports_stderr(self):
        with patch.object(cli, '_execute', return_value=completed('', 5, 'strata: boom\n')):
            with self.assertRaises(cli.StrataError) as caught:
                cli.run_json(['doctor'], 30)
        self.assertIn('strata: boom', str(caught.exception))

    def test_running_passes_a_list_with_json_output(self):
        with patch.object(cli, '_execute', return_value=completed('{"ok": true, "running": []}')) as run:
            self.assertEqual(cli.running(), [])
        command, env, timeout, check = run.call_args[0]
        self.assertEqual(command, ['strata', 'launch', '--status', '--output', 'json'])
        self.assertEqual(timeout, 30)

    def test_presets_and_show_key(self):
        with patch.object(cli, '_execute', return_value=completed('{"ok": true, "presets": [{"name": "Office"}]}')):
            self.assertEqual(cli.presets(), [{'name': 'Office'}])
        with patch.object(cli, '_execute', return_value=completed('sk-abc\n')) as run:
            self.assertEqual(cli.show_key('Office'), 'sk-abc')
        self.assertEqual(run.call_args[0][0], ['strata', 'launch', '--show-key', '--preset', 'Office'])
        with patch.object(cli, '_execute', return_value=completed('No key is set.\n', 1)):
            self.assertIsNone(cli.show_key(None))

    def test_stop_succeeds_on_plain_text_and_exit_zero(self):
        # `launch --stop` prints only text ("Stopped office."), never JSON (strata_cli/launch/cmd.py _stop_all).
        with patch.object(cli, '_execute', return_value=completed('Stopped office.\n')) as run:
            cli.stop('Office')
        self.assertEqual(run.call_args[0][0], ['strata', 'launch', '--stop', '--preset', 'Office'])

    def test_stop_failure_raises_its_message(self):
        with patch.object(cli, '_execute', return_value=completed('Could not stop office: busy.\n', 1)):
            with self.assertRaises(cli.StrataError) as caught:
                cli.stop('Office')
        self.assertIn('Could not stop office', str(caught.exception))


def script(directory, body):
    path = Path(directory) / 'fake_strata.py'
    path.write_text(textwrap.dedent(body), encoding='utf-8')
    return path


class ProcessTests(unittest.TestCase):
    """Real processes: a child that keeps the output open must never block Verna."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)

    def use(self, body):
        path = script(self.directory.name, body)
        patcher = patch.object(cli, 'command', return_value=([sys.executable, str(path)], dict(os.environ)))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_child_holding_output_does_not_block(self):
        self.use('''
            import json, subprocess, sys
            subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)'], close_fds=False)
            print(json.dumps({"ok": True, "running": []}), flush=True)
        ''')
        started = time.monotonic()
        self.assertEqual(cli.running(), [])
        self.assertLess(time.monotonic() - started, 10)

    def test_timeout_kills_and_reports(self):
        self.use('import time\ntime.sleep(20)\n')
        started = time.monotonic()
        with self.assertRaises(cli.StrataError) as caught:
            cli.run_json(['launch', '--status'], 1)
        self.assertEqual(str(caught.exception), 'Strata não respondeu em 1s.')
        self.assertLess(time.monotonic() - started, 10)

    def test_cancel_kills_promptly(self):
        self.use('import time\ntime.sleep(20)\n')
        started = time.monotonic()
        def check():
            if time.monotonic() - started > .3:
                raise TimeoutError('cancelled')
        with self.assertRaises(TimeoutError):
            cli.run_json(['launch', '--status'], 30, check=check)
        self.assertLess(time.monotonic() - started, 10)

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
