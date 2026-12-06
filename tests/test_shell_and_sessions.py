"""Shell, timeouts and background commands (review findings H2, H7, H11)."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import action_log, process_session, run_command, tool_result
from tools.tool_input_repair import repair

GIT_BASH = run_command.git_bash()


class TheShellIsDisclosed(unittest.TestCase):
    @unittest.skipUnless(os.name == 'nt', 'PowerShell is the default shell on Windows only')
    def test_the_schema_names_powershell_and_its_separator(self):
        description = run_command.SCHEMA['function']['description']
        self.assertIn('PowerShell 5.1', description)
        self.assertIn('&&', description)

    @unittest.skipIf(os.name == 'nt', 'bash is the default shell off Windows')
    def test_the_schema_names_bash_elsewhere(self):
        description = run_command.SCHEMA['function']['description']
        self.assertIn('bash by default', description)
        self.assertNotIn('PowerShell', description)

    def test_bash_never_means_the_wsl_launcher(self):
        if GIT_BASH:
            self.assertNotIn('system32', str(GIT_BASH).lower())
            self.assertNotIn('windowsapps', str(GIT_BASH).lower())


@unittest.skipUnless(GIT_BASH and os.name == 'nt', 'Git Bash on Windows (elsewhere bash is the default shell)')
class BashSyntaxRuns(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = tmp.name

    def test_a_bash_tool_call_runs_in_bash(self):
        fixed = repair('bash', {'command': 'echo one && echo two'}, [run_command.SCHEMA])
        self.assertEqual(fixed.name, 'run_command')
        self.assertEqual(fixed.args.get('shell'), 'bash')
        result = tool_result.normalize(run_command.run({**fixed.args, 'cwd': self.cwd}))
        self.assertTrue(result['ok'], result['error'])
        self.assertIn('two', result['data']['stdout'])

    def test_bash_syntax_that_powershell_cannot_parse_is_rerun_in_bash(self):
        result = tool_result.normalize(run_command.run({'command': 'echo one && echo two', 'cwd': self.cwd}))
        self.assertTrue(result['ok'], result['error'])
        self.assertIn('one', result['data']['stdout'])
        self.assertIn('two', result['data']['stdout'])
        self.assertIn('bash', result['data']['shell_retry'])

    def test_a_powershell_runtime_error_is_not_rerun(self):
        result = tool_result.normalize(run_command.run({'command': 'Get-Item C:/definitely/missing/path',
                                                        'cwd': self.cwd}))
        self.assertFalse(result['ok'])
        self.assertNotIn('shell_retry', result['data'])


class JsonArgvInACommandString(unittest.TestCase):
    def test_a_json_array_in_command_runs_as_argv(self):
        with tempfile.TemporaryDirectory() as cwd:
            text = json.dumps([sys.executable, '-c', 'print(40 + 2)'])
            result = tool_result.normalize(run_command.run({'command': text, 'cwd': cwd}))
        self.assertTrue(result['ok'], result['error'])
        self.assertIn('42', result['data']['stdout'])


class JsonArgvInsideArgv(unittest.TestCase):
    """Seen in the final eval: argv=['["python", "-m", "unittest"]'] failed to launch."""

    def test_a_one_item_argv_holding_a_json_array_runs_as_that_array(self):
        with tempfile.TemporaryDirectory() as cwd:
            argv = [json.dumps([sys.executable, '-c', 'print(6 * 7)'])]
            result = tool_result.normalize(run_command.run({'argv': argv, 'cwd': cwd}))
        self.assertTrue(result['ok'], result['error'])
        self.assertIn('42', result['data']['stdout'])

    def test_an_unmet_expectation_names_the_launch_error(self):
        from App.verna_core import VernaCore
        result = VernaCore._apply_expect({'exit_code': 0}, tool_result.normalize(
            {'exit_code': None, 'error': 'Cannot start: [WinError 2] file not found', 'stdout': '', 'stderr': ''}))
        self.assertIn('WinError 2', result['error']['message'])


class LongCommandsMoveToTheBackground(unittest.TestCase):
    def test_the_default_hard_limit_is_generous(self):
        with patch.object(process_session, 'launch', return_value={'running': False, 'exit_code': 0,
                                                                   'terminated': False}) as launch, \
                patch.object(process_session, 'encode_report', side_effect=lambda r: json.dumps(r)):
            run_command.run({'command': 'echo hi'})
        self.assertGreaterEqual(launch.call_args[0][3], 1800)

    def test_a_command_still_running_after_the_wait_keeps_running(self):
        from App.verna_core import VernaCore
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as audit, \
                patch.object(action_log, 'DB_PATH', Path(audit) / 'a.sqlite3'), \
                patch.object(run_command, 'FOREGROUND_SECONDS', 1):
            (Path(folder) / 'app.py').write_text("print('hi')\n")
            core = VernaCore(None, persistir=False, confirm=lambda n, a: True)
            core._project_folder = folder
            results = []

            def turn(self):
                self._executar_chamadas([('run_command', {'argv': [sys.executable, '-c',
                                                                   'import time; time.sleep(3); print("done")']})])
                results.append(tool_result.normalize(self.historico[-1]['content']))
                self._executar_chamadas([('file_ops', {'action': 'read', 'path': 'app.py'})])
                results.append(tool_result.normalize(self.historico[-1]['content']))
                session = results[0]['data']['session_id']
                time.sleep(3)
                self._executar_chamadas([('process_session', {'action': 'poll', 'session_id': session})])
                results.append(tool_result.normalize(self.historico[-1]['content']))

            core._runtime_harness.run_turn(core, turn)
        started, read, polled = results
        self.assertTrue(started['ok'], started['error'])
        self.assertTrue(started['data']['running'])
        self.assertTrue(started['data']['backgrounded'])
        self.assertTrue(read['ok'], read['error'])
        self.assertFalse(polled['data']['running'])
        self.assertIn('done', polled['data']['stdout'])


class BackgroundSessionsDoNotLockFiles(unittest.TestCase):
    def test_reads_edits_and_greps_work_while_a_yielded_command_runs(self):
        from App.verna_core import VernaCore
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as audit, \
                patch.object(action_log, 'DB_PATH', Path(audit) / 'a.sqlite3'):
            (Path(folder) / 'app.py').write_text("print('hi')\n")
            core = VernaCore(None, persistir=False, confirm=lambda n, a: True)
            core._project_folder = folder
            statuses = []

            def turn(self):
                self._executar_chamadas([('run_command', {'argv': [sys.executable, '-c', 'import time; time.sleep(20)'],
                                                          'yield_time_ms': 300})])
                for call in (('file_ops', {'action': 'read', 'path': 'app.py'}),
                             ('file_ops', {'action': 'edit', 'path': 'app.py', 'find': "'hi'", 'replacement': "'yo'"}),
                             ('file_ops', {'action': 'grep', 'path': '.', 'regex': 'print'})):
                    self._executar_chamadas([call])
                    statuses.append(tool_result.normalize(self.historico[-1]['content'])['status'])

            core._runtime_harness.run_turn(core, turn)
            self.assertEqual(statuses, ['ok', 'ok', 'ok'])
            self.assertEqual((Path(folder) / 'app.py').read_text(), "print('yo')\n")


class FastPythonChecks(unittest.TestCase):
    """H11: a Python edit that introduces an undefined name is reported, in milliseconds."""

    def test_python_files_use_the_python_checker(self):
        from tools.post_edit_check import checker_for
        self.assertEqual(checker_for(Path('a.py')), 'python')

    def test_an_undefined_name_is_found(self):
        from tools.post_edit_check import run_check, _ruff_path
        if not _ruff_path():
            self.fail('ruff is a runtime requirement (requirements.txt) and must be installed')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'm.py'
            path.write_text('def f():\n    return undefined_thing\n')
            started = time.monotonic()
            report = run_check(path)
        self.assertEqual(report['status'], 'ok')
        self.assertEqual([e['rule'] for e in report['errors']], ['F821'])
        self.assertLess(time.monotonic() - started, 5)


from tests.inference_isolation import isolate_module  # noqa: E402
isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
