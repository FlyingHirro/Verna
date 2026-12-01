"""Context and round waste found in the 2026-12 harness review (H1, H8, H9, H10)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import action_log, tool_result


class FailedCommandsAreSentOnce(unittest.TestCase):
    """H1: a failing command's output must not be repeated as a repr in error.message."""

    def test_failure_envelope_carries_the_output_once(self):
        stdout = ''.join(f'FAIL test_{i}: expected {i} got {i + 1}\n' for i in range(600))
        report = {'exit_code': 1, 'stdout': stdout, 'stderr': 'AssertionError: boom\n', 'timed_out': False}
        envelope = tool_result.dumps(report)
        self.assertLess(len(envelope), 1.2 * len(stdout) + 1500)
        message = tool_result.normalize(envelope)['error']['message']
        self.assertIn('exit code 1', message)
        self.assertIn('AssertionError: boom', message)
        self.assertLess(len(message), 400)

    def test_an_explicit_error_text_is_kept(self):
        envelope = tool_result.normalize({'error': 'file not found: a.py'})
        self.assertEqual(envelope['error']['message'], 'file not found: a.py')

    def test_a_real_failing_command_through_the_core_is_not_duplicated(self):
        from App.verna_core import VernaCore
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as audit, \
                patch.object(action_log, 'DB_PATH', Path(audit) / 'a.sqlite3'):
            core = VernaCore(None, persistir=False, confirm=lambda n, a: True)
            core._project_folder = folder
            code = "import sys\nfor i in range(300): print('line', i, 'x' * 40)\nsys.exit(1)"
            core._runtime_harness.run_turn(core, lambda self: self._executar_chamadas(
                [('run_command', {'argv': [sys.executable, '-c', code]})]))
            content = core.historico[-1]['content']
            stdout = tool_result.normalize(content)['data']['stdout']
            self.assertLess(len(content), 1.2 * len(stdout) + 2500)


class CreateToolBudgetOnlyWithTheSkill(unittest.TestCase):
    """H8: mentioning 'tool' in a coding request must not switch to the tool-creation budget."""

    def run_turn(self, text):
        from App.verna_core import VernaCore
        from tools.model_config import timeout
        seen = []

        def fake(self, payload, timeout):
            seen.append((payload['options'], timeout))
            return {'message': {'role': 'assistant', 'content': 'ok'}}

        with tempfile.TemporaryDirectory() as audit, patch.object(action_log, 'DB_PATH', Path(audit) / 'a.sqlite3'), \
                patch.object(VernaCore, '_consultar_com_recuperacao', fake), \
                patch('tools.memory.search', side_effect=RuntimeError):
            core = VernaCore(None, persistir=False)
            core.enviar_mensagem(text)
        return seen[0], timeout

    def test_fixing_a_file_under_tools_keeps_the_chat_budget(self):
        (options, deadline), timeout = self.run_turn('fix the bug in tools/registry.py')
        self.assertEqual(deadline, timeout('chat'))
        self.assertNotIn('draft_num_predict', options)

    def test_the_create_tool_skill_switches_to_the_creation_budget(self):
        (options, deadline), timeout = self.run_turn('@create-tool make a tool that reads my calendar')
        self.assertEqual(deadline, timeout('tool_creation'))


class ReadResultsAreLean(unittest.TestCase):
    """H9: a read returns the text plus what an edit needs, not a page of metadata."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_a_small_read_has_no_hash_or_boilerplate(self):
        from tools import file_ops
        (self.folder / 'a.py').write_text("print('a')\n")
        envelope = file_ops.run({'action': 'read', 'path': str(self.folder / 'a.py')})
        data = tool_result.normalize(envelope)['data']
        self.assertIn('revision', data)
        for noise in ('sha256', 'edit_hint', 'continuation'):
            self.assertNotIn(noise, data)
        self.assertLess(len(envelope) - len(str(self.folder)), 260)

    def test_a_multi_read_of_small_files_stays_small(self):
        from tools import file_ops
        for i in range(3):
            (self.folder / f'm{i}.py').write_text(f'def f{i}():\n    return {i}\n')
        envelope = file_ops.run({'action': 'read', 'path': str(self.folder), 'paths': ['m*.py']})
        self.assertLess(len(envelope) - 3 * len(str(self.folder)), 700)

    def test_a_truncated_read_still_says_where_to_continue(self):
        from tools import file_ops
        (self.folder / 'big.txt').write_text('x' * 20000)
        data = tool_result.normalize(file_ops.run({'action': 'read', 'path': str(self.folder / 'big.txt')}))['data']
        self.assertTrue(data['truncated'])
        self.assertEqual(data['next_offset'], 16000)


class ReadsCountForTheWholeConversation(unittest.TestCase):
    """H10: a file read in an earlier turn may be replaced if it has not changed since."""

    def test_write_after_a_read_in_an_earlier_turn(self):
        from App.verna_core import VernaCore
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as audit, \
                patch.object(action_log, 'DB_PATH', Path(audit) / 'a.sqlite3'):
            (Path(folder) / 'app.py').write_text("print('hi')\n")
            core = VernaCore(None, persistir=False, confirm=lambda n, a: True)
            core._project_folder = folder

            def turn(calls):
                core._runtime_harness.run_turn(core, lambda self: self._executar_chamadas(calls))
                return tool_result.normalize(core.historico[-1]['content'])

            self.assertTrue(turn([('file_ops', {'action': 'read', 'path': 'app.py'})])['ok'])
            result = turn([('file_ops', {'action': 'write', 'path': 'app.py', 'text': "print('b')\n"})])
            self.assertTrue(result['ok'], result['error'])
            self.assertEqual((Path(folder) / 'app.py').read_text(), "print('b')\n")

    def test_a_file_changed_outside_since_the_read_is_still_refused(self):
        from App.verna_core import VernaCore
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as audit, \
                patch.object(action_log, 'DB_PATH', Path(audit) / 'a.sqlite3'):
            target = Path(folder) / 'app.py'
            target.write_text("print('hi')\n")
            core = VernaCore(None, persistir=False, confirm=lambda n, a: True)
            core._project_folder = folder

            def turn(calls):
                core._runtime_harness.run_turn(core, lambda self: self._executar_chamadas(calls))
                return tool_result.normalize(core.historico[-1]['content'])

            turn([('file_ops', {'action': 'read', 'path': 'app.py'})])
            target.write_text("print('user edit')\n")
            result = turn([('file_ops', {'action': 'edit', 'path': 'app.py', 'find': 'user edit', 'replacement': 'x'})])
            self.assertEqual(result['status'], 'conflict')
            self.assertEqual(target.read_text(), "print('user edit')\n")


from tests.inference_isolation import isolate_module  # noqa: E402
isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
