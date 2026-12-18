"""The completion gate blocks only on real, nameable, clearable failures."""
import json
import os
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


class CoreCase(unittest.TestCase):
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


class GateTests(CoreCase):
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

    def test_passing_tests_preserve_command_failures_timeouts_included(self):
        self.record('run_command', {'command': 'cargo test 2>&1 | tail'}, command_result(101))
        self.record('run_command', {'command': 'cargo build'}, tool_result.dumps({'running': False}, 'timeout'))
        self.assertEqual(len(self.core._failed_mutations), 2)
        self.core._verification = VerificationState(str(self.root))
        receipt = {'passed': True, 'tested_files': [], 'snapshot': {}}
        with patch('App.core_outcomes.take_receipt', return_value=receipt):
            self.core._record_tool_outcome('run_tests', {}, tool_result.dumps({'receipt_id': 'r1'}), None, False)
        self.assertEqual(len(self.core._failed_mutations), 2)


class NothingRanTests(CoreCase):
    """Failures where the program refused the text before running any of it: no rerun can clear them."""

    def test_python_that_does_not_compile_is_not_a_failed_change(self):
        code = 'ls -la /tmp; echo "---"'
        stderr = ('  File "/tmp/verna-code-x/snippet.py", line 1\n    ls -la /tmp; echo "---"\n'
                  '          ^\nSyntaxError: invalid syntax\n')
        self.record('execute_code', {'language': 'python', 'code': code},
                    command_result(1, 'exit code 1: SyntaxError: invalid syntax', stderr=stderr))
        self.assertEqual(self.core._failed_mutations, {})

    def test_a_syntax_error_raised_while_running_still_counts(self):
        stderr = ('Traceback (most recent call last):\n  File "/tmp/snippet.py", line 2, in <module>\n'
                  '    compile("(", "x", "exec")\n  File "x", line 1\n    (\n    ^\nSyntaxError: unexpected EOF\n')
        self.record('execute_code', {'language': 'python', 'code': 'open("x", "w")\ncompile("(", "x", "exec")'},
                    command_result(1, stderr=stderr))
        self.assertEqual(len(self.core._failed_mutations), 1)

    def test_python_syntax_errors_from_a_shell_command_still_count(self):
        stderr = '  File "build.py", line 9\n    x = (\n        ^\nSyntaxError: unexpected EOF\n'
        self.record('execute_code', {'language': 'shell', 'code': 'rm -rf out; python build.py'},
                    command_result(1, stderr=stderr))
        self.assertEqual(len(self.core._failed_mutations), 1)

    def test_bash_that_does_not_parse_on_its_first_line_is_not_a_failed_change(self):
        code = "const { chromium } = require('playwright');"
        stderr = ("/usr/bin/bash: -c: line 1: syntax error near unexpected token `('\n"
                  f"/usr/bin/bash: -c: line 1: `{code}'\n")
        self.record('execute_code', {'language': 'shell', 'code': code}, command_result(2, stderr=stderr))
        self.record('run_command', {'command': code}, command_result(2, stderr=stderr))
        self.assertEqual(self.core._failed_mutations, {})

    def test_an_unclosed_construct_opened_on_the_first_line_never_ran(self):
        stderr = "bash: -c: line 2: syntax error: unexpected end of file from `(' command on line 1\n"
        self.record('run_command', {'command': 'rm -rf build; ('}, command_result(2, stderr=stderr))
        self.assertEqual(self.core._failed_mutations, {})

    def test_python_sent_to_bash_ran_nothing_but_missing_commands(self):
        code = 'from playwright.sync_api import sync_playwright\nwith sync_playwright() as p:\n    p.start()'
        stderr = ('/usr/bin/bash: line 1: from: command not found\n'
                  "/usr/bin/bash: -c: line 2: syntax error near unexpected token `('\n"
                  "/usr/bin/bash: -c: line 2: `with sync_playwright() as p:'\n")
        self.record('execute_code', {'language': 'shell', 'code': code}, command_result(2, stderr=stderr))
        self.assertEqual(self.core._failed_mutations, {})

    def test_lines_that_ran_before_a_later_syntax_error_still_count(self):
        stderr = "bash: -c: line 2: syntax error near unexpected token `('\nbash: -c: line 2: `foo('\n"
        self.record('run_command', {'command': 'rm -f data.db\nfoo('}, command_result(2, stderr=stderr))
        self.assertEqual(len(self.core._failed_mutations), 1)

    def test_a_missing_command_with_a_redirect_still_counts(self):
        # The shell opens (and truncates) the file before it looks the command up.
        stderr = ('bash: line 1: from: command not found\n'
                  "bash: -c: line 2: syntax error near unexpected token `('\nbash: -c: line 2: `f('\n")
        self.record('run_command', {'command': 'from x > notes.txt\nf('}, command_result(2, stderr=stderr))
        self.assertEqual(len(self.core._failed_mutations), 1)

    def test_a_file_edit_that_left_no_file_changed_nothing(self):
        (self.root / 'test_scene.py').write_text('x')
        bad = str(self.root / 'test_scene.py' / 'tests' / 'test_scene.py')
        crash = tool_result.dumps("Error running tool 'file_ops': NotADirectoryError: [Errno 20] Not a directory",
                                  'error')
        self.record('file_ops', {'action': 'edit', 'path': bad, 'edits': [{'find': 'a', 'replacement': 'b'}]},
                    crash)
        self.record('file_ops', {'action': 'write', 'path': str(self.root / 'nope' / 'a.txt'), 'text': 'x'},
                    tool_result.dumps('Error running tool: OSError', 'error'))
        self.assertEqual(self.core._failed_mutations, {})

    def test_file_failures_that_may_have_changed_something_still_count(self):
        existing = self.root / 'kept.txt'
        existing.write_text('x')
        self.record('file_ops', {'action': 'edit', 'path': str(existing), 'edits': [{'find': 'a', 'replacement': 'b'}]},
                    tool_result.dumps('Error running tool: OSError', 'error'))
        self.record('file_ops', {'action': 'delete', 'path': str(self.root / 'gone.txt')},
                    tool_result.dumps('Error running tool: OSError', 'error'))
        self.record('file_ops', {'action': 'write', 'path': 'relative.txt', 'text': 'x'},
                    tool_result.dumps('Error running tool: OSError', 'error'))
        self.assertEqual(len(self.core._failed_mutations), 3)


class RetryAndInherentExitTests(CoreCase):
    """B73: a successful near-retry clears the failure, and a command whose non-zero exit
    is its true answer never enters the registry in the first place."""

    def test_a_grep_that_found_nothing_is_a_true_answer_not_a_failed_change(self):
        self.record('run_command', {'command': 'grep -c TODO src/models.rs'}, command_result(1))
        self.record('run_command', {'argv': ['grep', '-c', 'TODO', 'src/models.rs']}, command_result(1))
        self.assertEqual(self.core._failed_mutations, {})

    def test_a_diff_saying_the_files_differ_is_a_true_answer_not_a_failed_change(self):
        self.record('run_command', {'command': 'diff a.txt b.txt'}, command_result(1))
        self.assertEqual(self.core._failed_mutations, {})

    def test_a_search_tool_error_still_counts(self):
        self.record('run_command', {'command': 'grep -c TODO src/models.rs'},
                    command_result(2, stderr='grep: src/models.rs: No such file or directory'))
        self.record('run_command', {'command': 'grep -c TODO src/models.rs'},
                    command_result(1, stderr='grep: src/models.rs: Permission denied'))
        (entry,) = self.core._failed_mutations.values()  # one command, repeated: counted, not duplicated
        self.assertEqual(entry.get('repeats'), 2)

    def test_an_unrelated_failing_command_still_counts(self):
        self.record('run_command', {'command': 'false'}, command_result(1))
        self.assertEqual(len(self.core._failed_mutations), 1)

    def test_a_successful_retry_with_a_harmless_suffix_clears_the_failure(self):
        self.record('run_command', {'command': 'make build'}, command_result(2))
        self.assertEqual(len(self.core._failed_mutations), 1)
        self.record('run_command', {'command': 'make build || true'}, tool_result.dumps({'running': False}, 'ok'))
        self.assertEqual(self.core._failed_mutations, {})

    def test_a_successful_retry_in_another_command_tool_clears_the_failure(self):
        # The pkill self-infliction case: the same command run through the other tool.
        self.record('execute_code', {'language': 'shell', 'code': 'pkill -f wren-server'},
                    command_result(1, 'wren-server: no process found'))
        self.assertEqual(len(self.core._failed_mutations), 1)
        self.record('run_command', {'command': 'pkill -f wren-server'}, tool_result.dumps({'running': False}, 'ok'))
        self.assertEqual(self.core._failed_mutations, {})

    def test_a_different_command_succeeding_does_not_clear_the_failure(self):
        self.record('run_command', {'command': 'rm -rf out'}, command_result(2))
        self.record('run_command', {'command': 'rm -rf build'}, tool_result.dumps({'running': False}, 'ok'))
        self.assertEqual(len(self.core._failed_mutations), 1)

    def test_repeated_identical_failures_are_counted_and_shown(self):
        for _ in range(3):
            self.record('run_command', {'command': 'cargo test 2>&1 | tail'}, command_result(101))
        (entry,) = self.core._failed_mutations.values()
        self.assertEqual(entry.get('repeats'), 3)
        self.assertIn('3 times', self.core._completion_error())


class PlanOutputTests(unittest.TestCase):
    """B74: '~' and $HOME outputs expand at declaration; they are never resolved literally
    under the project directory."""

    def plan(self, outputs):
        return {'plan': [{'step': 'write the review', 'status': 'pending'}], 'outputs': outputs}

    def test_tilde_and_home_outputs_are_accepted_at_declaration(self):
        from tools.update_plan import validate
        for name in ('~/Documents/Zephyr/Reviews/UI_Review.md', '$HOME/notes/out.md', 'notes/out.md'):
            plan = validate(self.plan([name]))
            self.assertIn(name, plan['outputs'])

    def test_anchored_outputs_without_a_home_prefix_are_still_rejected(self):
        from tools.update_plan import validate
        for name in ('/etc/passwd', '../escape.md', 'C:\\Windows\\x.md' if os.name == 'nt' else 'x\u0000y'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                validate(self.plan([name]))

    def test_the_core_registers_the_expanded_path_and_never_creates_a_literal_tilde(self):
        import shutil
        from tools.verification import VerificationState
        home = tempfile.mkdtemp()
        project = tempfile.mkdtemp()
        self.addCleanup(lambda: shutil.rmtree(home, ignore_errors=True))
        self.addCleanup(lambda: shutil.rmtree(project, ignore_errors=True))
        with patch.dict(os.environ, {'HOME': home}, clear=False):
            core = VernaCore(None, persistir=False)
            core._project_folder = project
            core._verification = VerificationState(project)
            core._executar_operacao('update_plan', self.plan(['~/Reviews/UI_Review.md']), False)
            self.assertEqual(core._verification.required_outputs, {str(Path(home) / 'Reviews' / 'UI_Review.md')})
        self.assertFalse((Path(project) / '~').exists())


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
