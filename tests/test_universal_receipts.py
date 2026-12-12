"""Section 5.3: any recognised test command yields a receipt; `expect` is checked by the harness."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import action_log, tool_result


class Recognition(unittest.TestCase):
    def test_common_test_runners_are_recognised(self):
        from tools.test_receipts import test_runner
        for args, runner in (({'command': 'python -m pytest -q'}, 'python -m pytest'),
                             ({'argv': [sys.executable, '-m', 'unittest', 'discover', '-s', 'tests']}, 'python -m unittest'),
                             ({'command': 'npm test'}, 'npm test'), ({'command': 'npm run test'}, 'npm run test'),
                             ({'command': 'cargo test --quiet'}, 'cargo test'), ({'command': 'go test ./...'}, 'go test'),
                             ({'command': 'dotnet test'}, 'dotnet test'), ({'command': 'pytest tests'}, 'pytest')):
            self.assertEqual(test_runner(args), runner, args)
        self.assertIsNone(test_runner({'command': 'python app.py'}))
        self.assertIsNone(test_runner({'command': 'npm test; rm -rf x'}))

    def test_counts_are_parsed_from_common_outputs(self):
        from tools.test_receipts import parse_counts
        self.assertEqual(parse_counts('==== 5 passed, 1 failed in 0.3s ===='), (6, 1))
        self.assertEqual(parse_counts('Ran 4 tests in 0.01s\n\nOK'), (4, 0))
        self.assertEqual(parse_counts('Ran 4 tests in 0.01s\n\nFAILED (failures=1, errors=2)'), (4, 3))
        self.assertEqual(parse_counts('Tests:       1 failed, 4 passed, 5 total'), (5, 1))
        self.assertEqual(parse_counts('test result: ok. 7 passed; 0 failed; 0 ignored'), (7, 0))
        self.assertEqual(parse_counts('# tests 3\n# pass 3\n# fail 0'), (3, 0))
        self.assertEqual(parse_counts('nothing recognisable'), (None, None))


def call(name, args):
    return {'message': {'role': 'assistant', 'content': '', 'tool_calls': [{'function': {'name': name, 'arguments': args}}]}}


def say(text):
    return {'message': {'role': 'assistant', 'content': text}}


class InTheLoop(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)
        (self.project / 'calc.py').write_text('def add(a, b):\n    return a - b\n', encoding='utf-8')
        (self.project / 'tests').mkdir()
        (self.project / 'tests' / 'test_calc.py').write_text(
            'import unittest, calc\nclass T(unittest.TestCase):\n    def test_add(self):\n'
            '        self.assertEqual(calc.add(2, 3), 5)\n', encoding='utf-8')
        audit = tempfile.TemporaryDirectory()
        self.addCleanup(audit.cleanup)
        for patcher in (patch.object(action_log, 'DB_PATH', Path(audit.name) / 'a.sqlite3'),
                        patch('tools.memory.search', side_effect=RuntimeError)):
            patcher.start()
            self.addCleanup(patcher.stop)
        from App.verna_core import VernaCore
        self.core = VernaCore(None, persistir=False, confirm=lambda n, a: True)
        self.core._project_folder = str(self.project)

    def turn(self, script):
        from App.verna_core import VernaCore
        script = list(script)
        with patch.object(VernaCore, '_consultar_com_recuperacao', lambda c, p, timeout: script.pop(0)):
            return self.core.enviar_mensagem('fix add')

    def unittest_cmd(self):
        return {'argv': [sys.executable, '-m', 'unittest', 'discover', '-s', 'tests']}

    def test_a_passing_test_command_verifies_the_edit(self):
        self.turn([call('file_ops', {'action': 'edit', 'path': 'calc.py', 'find': 'a - b', 'replacement': 'a + b'}),
                   call('run_command', self.unittest_cmd()), say('Fixed.')])
        outcome = self.core._turn_outcome
        self.assertEqual(outcome['verification'], 'verified')
        check = outcome['ledger']['checks'][-1]
        self.assertEqual((check['passed'], check['tests_run'], check['runner']), (True, 1, 'python -m unittest'))

    def test_a_failing_test_command_is_a_failed_check_not_a_tool_error_loop(self):
        self.turn([call('run_command', self.unittest_cmd()), say('Tests fail.')])
        check = self.core._turn_outcome['ledger']['checks'][-1]
        self.assertFalse(check['passed'])

    def test_an_edit_after_the_test_run_is_not_covered(self):
        self.turn([call('file_ops', {'action': 'edit', 'path': 'calc.py', 'find': 'a - b', 'replacement': 'a + b'}),
                   call('run_command', self.unittest_cmd()),
                   call('file_ops', {'action': 'edit', 'path': 'calc.py', 'find': 'a + b', 'replacement': 'b + a'}),
                   say('Done.')])
        self.assertEqual(self.core._turn_outcome['verification'], 'unverified')

    def test_expect_is_checked_by_the_harness(self):
        self.core._runtime_harness.run_turn(self.core, lambda self: self._executar_chamadas([
            ('run_command', {'argv': [sys.executable, '-c', 'print("hello")'], 'expect': {'contains': 'hello'}})]))
        met = tool_result.normalize(self.core.historico[-1]['content'])
        self.core._runtime_harness.run_turn(self.core, lambda self: self._executar_chamadas([
            ('run_command', {'argv': [sys.executable, '-c', 'print("hello")'], 'expect': {'contains': 'bye'}})]))
        unmet = tool_result.normalize(self.core.historico[-1]['content'])
        self.assertTrue(met['ok'])
        self.assertTrue(met['data']['expect']['met'])
        self.assertFalse(unmet['ok'])
        self.assertIn('bye', unmet['error']['message'])

    def test_a_passing_universal_receipt_satisfies_the_autonomous_gate_for_any_file_type(self):
        (self.project / 'style.css').write_text('a{}', encoding='utf-8')
        command = self.unittest_cmd()
        self.core._runtime_harness.run_turn(self.core, lambda core: core._executar_chamadas([
            ('file_ops', {'action': 'edit', 'path': 'calc.py', 'find': 'a - b', 'replacement': 'a + b'}),
            ('file_ops', {'action': 'edit', 'path': 'style.css', 'find': 'a{}', 'replacement': 'a{color:red}'}),
            ('run_command', command)]))
        self.assertIsNone(self.core._verification.completion_error())

    def test_a_summary_beyond_max_output_chars_is_still_counted(self):
        # `node --test` and `cargo test` print their totals last; a small max_output_chars cut
        # them off, the receipt had tests_run=None and the autonomous gate crashed on it.
        cases = ''.join(f'    def test_check_number_{i}(self):\n        pass\n' for i in range(40))
        (self.project / 'tests' / 'test_many.py').write_text(
            'import unittest\nclass Many(unittest.TestCase):\n' + cases, encoding='utf-8')
        command = {**self.unittest_cmd(), 'cwd': str(self.project), 'max_output_chars': 300}
        command['argv'] = command['argv'] + ['-v']
        self.core._runtime_harness.run_turn(self.core, lambda core: core._executar_chamadas([
            ('file_ops', {'action': 'edit', 'path': 'calc.py', 'find': 'a - b', 'replacement': 'a + b'}),
            ('run_command', command)]))
        report = tool_result.normalize(self.core.historico[-1]['content'])
        self.assertTrue(report['data']['truncated'])
        receipt = self.core._verification.receipt
        self.assertIsNotNone(receipt)
        self.assertEqual(receipt['tests_run'], 41)
        self.assertTrue(receipt['passed'])

    def test_a_passing_receipt_with_an_unknown_count_does_not_crash_the_gate(self):
        from tools.test_receipts import receipt
        from tools.verification import VerificationState, project_snapshot
        state = VerificationState(self.project)
        (self.project / 'calc.py').write_text('def add(a, b):\n    return a + b\n', encoding='utf-8')
        snapshot = project_snapshot(self.project)
        state.receipt = receipt('node --test', str(self.project.resolve()),
                                {'stdout': 'ok 1 - two nodes loaded', 'stderr': '', 'exit_code': 0},
                                snapshot, snapshot)
        self.assertEqual((state.receipt['passed'], state.receipt['tests_run']), (True, None))
        self.assertIsNone(state.completion_error())


from tests.inference_isolation import isolate_module  # noqa: E402
isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
