"""The completion gate blocks only on real, nameable, clearable failures."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from App.core_task_state import _legacy_never_ran
from App.verna_core import VernaCore
from tools import action_log, tool_result
from tools.verification import VerificationState


def command_result(exit_code, error=None, **extra):
    data = {'running': False, 'exit_code': exit_code, 'timed_out': False, 'cancelled': False,
            'terminated': False, 'stdout': '', 'stderr': '', **extra}
    if error:
        data['error'] = error
    return tool_result.dumps(data, 'error')


class GateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        audit = patch.object(action_log, 'DB_PATH', self.root / 'actions.sqlite3')
        audit.start()
        self.addCleanup(audit.stop)
        self.core = VernaCore(None, persistir=False)
        self.core._project_folder = str(self.root)

    def record(self, name, args, result):
        self.core._record_tool_outcome(name, args, result, None, True)

    def test_refused_arguments_are_not_failed_changes(self):
        from tools.registry import dispatch
        result = dispatch('file_ops', {'action': 'edit', 'edits': [{'find': 'a', 'replacement': 'b'}]})
        self.assertIs(tool_result.payload(result)['executed'], False)
        self.record('file_ops', {'action': 'edit', 'edits': [{'find': 'a', 'replacement': 'b'}]}, result)
        self.assertEqual(self.core._failed_mutations, {})

    def test_a_program_that_never_started_is_not_a_failed_change(self):
        args = {'argv': ['["./target/release/wren", "--fixture"]'], 'cwd': str(self.root)}
        self.record('run_command', args, command_result(None, "FileNotFoundError: [Errno 2] No such file"))
        self.assertEqual(self.core._failed_mutations, {})

    def test_a_failed_command_is_recorded_by_name_with_its_error(self):
        self.record('run_command', {'command': 'grep -n Message src/models.rs'}, command_result(2))
        (entry,) = self.core._failed_mutations.values()
        self.assertEqual(entry['target'], 'grep -n Message src/models.rs')
        self.assertTrue(entry['error'])
        self.assertTrue(entry['at'])
        report = self.core._completion_error()
        self.assertIn('grep -n Message src/models.rs', report)
        self.assertIn('passing run_tests', report)

    def test_passing_tests_clear_command_failures_but_not_unknown_effects(self):
        self.record('run_command', {'command': 'cargo test 2>&1 | tail'}, command_result(101))
        self.record('run_command', {'command': 'cargo build'}, tool_result.dumps({'running': False}, 'timeout'))
        self.assertEqual(len(self.core._failed_mutations), 2)
        self.core._verification = VerificationState(str(self.root))
        receipt = {'passed': True, 'tested_files': [], 'snapshot': {}}
        with patch('App.verna_core.take_receipt', return_value=receipt):
            self.core._record_tool_outcome('run_tests', {}, tool_result.dumps({'receipt_id': 'r1'}), None, False)
        remaining = [entry['target'] for entry in self.core._failed_mutations.values()]
        self.assertEqual(remaining, ['cargo build'])
        self.assertIn('effects unknown', self.core._completion_error())


class LegacyCheckpoints(unittest.TestCase):
    def test_saved_entries_from_calls_that_never_ran_are_dropped(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(lambda: Path(folder).rmdir())
        old = {'tool': 'file_ops', 'status': 'error', 'uncertain': False}
        self.assertTrue(_legacy_never_ran(json.dumps(['file_ops', 'edit']), old))
        self.assertTrue(_legacy_never_ran(json.dumps(['file_ops', folder]), old))
        self.assertFalse(_legacy_never_ran(json.dumps(['file_ops', folder + '/src/main.rs']), old))
        self.assertFalse(_legacy_never_ran(json.dumps(['file_ops', 'edit']), {**old, 'uncertain': True}))
        self.assertFalse(_legacy_never_ran(json.dumps(['run_command', 'command:abc']), {**old, 'tool': 'run_command'}))
        self.assertFalse(_legacy_never_ran(json.dumps(['file_ops', 'edit']), {**old, 'target': 'edit'}))


from tests.inference_isolation import isolate_module  # noqa: E402

isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
