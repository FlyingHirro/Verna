"""Rounds lost to tool friction on cross_module_refactor (diagnosed 2026-12-01).

Every model round costs 11-20 s on the local GPU even when the model writes almost nothing,
so a refused call or a one-edit round is the expensive kind of waste:
- `"C:/.../python.exe" -m unittest` is a PowerShell parse error (a quoted program needs `&`);
  execute_code shell commands had no fallback and failed three times in a row;
- update_plan refused two in-progress steps, and the run then did one step per round;
- run_command refused a call carrying both command and argv although argv was runnable;
- five independent edits went out as five rounds.
"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import action_log, execute_code, run_command, tool_result, update_plan

PYTHON = sys.executable.replace('\\', '/')


class QuotedProgramsRunInPowerShell(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = tmp.name

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_run_command_runs_a_quoted_program_without_falling_back(self):
        result = tool_result.normalize(run_command.run({'command': f'"{PYTHON}" -c "print(6 * 7)"',
                                                        'cwd': self.cwd}))
        self.assertTrue(result['ok'], result['error'])
        self.assertIn('42', result['data']['stdout'])
        self.assertNotIn('shell_retry', result['data'])

    @unittest.skipUnless(sys.platform == 'win32', 'Windows PowerShell')
    def test_execute_code_shell_runs_a_quoted_program(self):
        result = tool_result.normalize(execute_code.run({'language': 'shell', 'cwd': self.cwd,
                                                         'code': f'"{PYTHON}" -c "print(6 * 7)"'}))
        self.assertTrue(result['ok'], result['error'])
        self.assertIn('42', result['data']['stdout'])

    def test_a_quoted_string_that_is_not_a_program_is_left_alone(self):
        argv = run_command.shell_argv('"hello world"', 'powershell')
        self.assertTrue(argv[-1].endswith('"hello world"'))
        self.assertNotIn('& "hello world"', argv[-1])


class PlansMayRunStepsInParallel(unittest.TestCase):
    def test_two_steps_in_progress_are_accepted(self):
        plan = update_plan.validate({'plan': [{'step': 'Rewrite tax.py', 'status': 'in_progress'},
                                              {'step': 'Flow region through cart', 'status': 'in_progress'},
                                              {'step': 'Add tests', 'status': 'pending'}]})
        self.assertEqual([s['status'] for s in plan['plan']], ['in_progress', 'in_progress', 'pending'])


class CommandAndArgvTogether(unittest.TestCase):
    def test_the_same_command_twice_runs_argv_with_a_note(self):
        # As in run 2: command "python -m unittest ..." plus argv with the venv's python.exe.
        with tempfile.TemporaryDirectory() as cwd:
            result = tool_result.normalize(run_command.run({
                'command': 'python -c "print(6 * 7)"', 'argv': [sys.executable, '-c', 'print(6 * 7)'], 'cwd': cwd}))
        self.assertTrue(result['ok'], result['error'])
        self.assertIn('42', result['data']['stdout'])
        self.assertIn('argv', result['data']['note'])

    def test_conflicting_command_and_argv_are_still_refused(self):
        with self.assertRaises(ValueError):
            run_command.run({'command': 'python -c "print(1)"', 'argv': [sys.executable, '-c', 'print(2)']})


class SingleEditRoundsGetAHint(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for i in range(4):
            (self.root / f'm{i}.py').write_text(f'value = {i}\n', encoding='utf-8')
        audit = tempfile.TemporaryDirectory()
        self.addCleanup(audit.cleanup)
        patcher = patch.object(action_log, 'DB_PATH', Path(audit.name) / 'a.sqlite3')
        patcher.start()
        self.addCleanup(patcher.stop)
        from App.verna_core import VernaCore
        self.core = VernaCore(None, persistir=False, confirm=lambda n, a: True)
        self.core._project_folder = str(self.root)

    def edit(self, *indices):
        calls = [('file_ops', {'action': 'edit', 'path': f'm{i}.py', 'find': f'value = {i}',
                               'replacement': f'value = {i}0'}) for i in indices]
        self.core._runtime_harness.run_turn(self.core, lambda core: core._executar_chamadas(calls))
        return tool_result.normalize(self.core.historico[-1]['content'])

    def test_the_second_single_edit_round_in_a_row_suggests_batching_once(self):
        first, second, third = self.edit(0), self.edit(1), self.edit(2)
        self.assertTrue(second['ok'], second['error'])
        self.assertNotIn('hint', first['data'])
        self.assertIn('same response', second['data']['hint'])
        self.assertNotIn('hint', third['data'])

    def test_a_batched_edit_round_resets_the_count(self):
        self.edit(0)
        self.edit(1, 2)
        self.assertNotIn('hint', self.edit(3)['data'])


from tests.inference_isolation import isolate_module  # noqa: E402
isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
