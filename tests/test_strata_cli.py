"""Strata CLI wrapper; subprocess is mocked, nothing is launched."""
import os
import subprocess
import tempfile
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
        self.assertEqual(str(caught.exception),
                         'Strata não encontrado. Instale o Strata ou informe o caminho do strata.cmd.')


class RunTests(unittest.TestCase):
    def setUp(self):
        self.locate = patch.object(cli, 'locate', return_value=Path('C:/S/strata.cmd'))
        self.locate.start()

    def tearDown(self):
        self.locate.stop()

    def test_run_json_parses_last_json_line(self):
        with patch('subprocess.run', return_value=completed('progress...\n{"ok": true, "presets": []}\n')):
            self.assertEqual(cli.run_json(['launch', '--list-presets'], 30), {'ok': True, 'presets': []})

    def test_run_json_ok_false_raises_with_error_text(self):
        with patch('subprocess.run', return_value=completed('{"ok": false, "error": "no such preset"}', returncode=2)):
            with self.assertRaises(cli.StrataError) as caught:
                cli.run_json(['launch', '--preset', 'x'], 30)
        self.assertEqual(str(caught.exception), 'no such preset')

    def test_nonzero_exit_without_json_reports_stderr(self):
        with patch('subprocess.run', return_value=completed('', returncode=5, stderr='strata: boom\n')):
            with self.assertRaises(cli.StrataError) as caught:
                cli.run_json(['doctor'], 30)
        self.assertIn('strata: boom', str(caught.exception))

    def test_run_json_timeout_raises(self):
        with patch('subprocess.run', side_effect=subprocess.TimeoutExpired(cmd='strata', timeout=30)):
            with self.assertRaises(cli.StrataError) as caught:
                cli.run_json(['launch', '--status'], 30)
        self.assertEqual(str(caught.exception), 'Strata não respondeu em 30s.')

    def test_args_are_a_list_and_no_shell(self):
        with patch('subprocess.run', return_value=completed('{"ok": true, "running": []}')) as run:
            self.assertEqual(cli.running(), [])
        args, kwargs = run.call_args
        command = args[0]
        self.assertIsInstance(command, list)
        self.assertEqual(command[0], str(Path('C:/S/strata.cmd')))
        self.assertEqual(command[1:], ['launch', '--status', '--output', 'json'])
        self.assertFalse(kwargs.get('shell'))
        self.assertEqual(kwargs['timeout'], 30)

    def test_presets_and_show_key(self):
        with patch('subprocess.run', return_value=completed('{"ok": true, "presets": [{"name": "Office"}]}')):
            self.assertEqual(cli.presets(), [{'name': 'Office'}])
        with patch('subprocess.run', return_value=completed('sk-abc\n')) as run:
            self.assertEqual(cli.show_key('Office'), 'sk-abc')
        self.assertEqual(run.call_args[0][0][1:], ['launch', '--show-key', '--preset', 'Office'])
        with patch('subprocess.run', return_value=completed('No key is set.\n', returncode=1)):
            self.assertIsNone(cli.show_key(None))


if __name__ == '__main__':
    unittest.main()
