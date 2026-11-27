"""Turn length: long tasks keep going while they make progress; the stop says why."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from App import verna_core
from App.verna_core import VernaCore
from tools import action_log


def setUpModule():
    from tools import permissions
    unittest.enterModuleContext(permissions.pinned('ask'))


def _call(name, args):
    return {'message': {'role': 'assistant', 'content': '',
                        'tool_calls': [{'function': {'name': name, 'arguments': args}}]}}


class ToolRoundBudgetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        audit = patch.object(action_log, 'DB_PATH', self.root / 'audit.sqlite3')
        audit.start()
        self.addCleanup(audit.stop)
        for index in range(200):
            (self.root / f'f{index}.txt').write_text(str(index), encoding='utf-8')
        self.core = VernaCore(None, persistir=False)
        self.core._project_folder = str(self.root)

    def _run(self, responses):
        with patch.object(self.core, '_preparar_toolkit'), \
                patch.object(self.core, '_consultar_com_recuperacao', side_effect=responses) as request:
            answer = self.core.enviar_mensagem('finish the project')
        return answer, request.call_count

    def test_progressing_turn_continues_past_the_base_round_limit(self):
        reads = [_call('file_ops', {'action': 'read', 'path': str(self.root / f'f{i}.txt')})
                 for i in range(verna_core.MAX_TOOL_ROUNDS + 10)]
        answer, calls = self._run(reads + [{'message': {'role': 'assistant', 'content': 'All done.'}}])
        self.assertEqual(answer, 'All done.')
        self.assertEqual(calls, verna_core.MAX_TOOL_ROUNDS + 11)

    def test_stalled_turn_stops_after_base_limit_and_says_why(self):
        # Alternating calls are never identical in a row, so only the round budget stops them.
        first = _call('file_ops', {'action': 'read', 'path': str(self.root / 'f0.txt')})
        second = _call('file_ops', {'action': 'read', 'path': str(self.root / 'f1.txt')})
        answer, calls = self._run([first, second] * 100)
        self.assertEqual(calls, verna_core.MAX_TOOL_ROUNDS)
        self.assertTrue(self.core._task_exhausted)
        self.assertNotIn('got stuck', answer)
        self.assertIn(f'{verna_core.MAX_TOOL_ROUNDS} tool steps', answer)
        self.assertIn('keep going', answer)

    def test_identical_repeats_stop_early_and_say_why(self):
        same = _call('file_ops', {'action': 'read', 'path': str(self.root / 'f0.txt')})
        answer, calls = self._run([same] * 200)
        self.assertLess(calls, 10)
        self.assertTrue(self.core._task_exhausted)
        self.assertIn('same file_ops call', answer)
        self.assertIn('keep going', answer)

    def test_progressing_turn_still_has_a_hard_ceiling(self):
        reads = [_call('file_ops', {'action': 'read', 'path': str(self.root / f'f{i}.txt')})
                 for i in range(200)]
        with patch.object(verna_core, 'MAX_TOOL_ROUNDS_TETO', 50):
            answer, calls = self._run(reads)
        self.assertEqual(calls, 50)
        self.assertIn('50-step limit', answer)
        self.assertIn('keep going', answer)

    def test_limit_message_reports_plan_progress(self):
        self.core._plan = {'plan': [{'step': 'a', 'status': 'completed'},
                                    {'step': 'b', 'status': 'in_progress'},
                                    {'step': 'c', 'status': 'pending'}]}
        self.assertIn('1 of 3 plan steps done', self.core._mensagem_limite_rodadas(40, parado=True))


class LeakedParameterRecoveryTests(unittest.TestCase):
    PARAMETERS = {
        'type': 'object',
        'properties': {'action': {'type': 'string'}},
        'anyOf': [{'properties': {'action': {'enum': ['read']}, 'path': {'type': 'string'},
                                  'offset': {'type': 'integer'}, 'lf_lines': {'type': 'array'}}}],
    }

    def recover(self, args):
        from tools.tool_call_recovery import recover_leaked_parameters
        return recover_leaked_parameters(args, self.PARAMETERS)

    def test_tag_folded_into_previous_value_becomes_its_own_argument(self):
        # Exact arguments Strata produced for action 1981 (conversation 337).
        leaked = {'action': '<parameter=path>\nC:\\projects\\Zephyr\\src\\app.js'}
        self.assertEqual(self.recover(leaked), {'path': 'C:\\projects\\Zephyr\\src\\app.js'})

    def test_value_before_the_tag_stays_with_its_key(self):
        leaked = {'action': 'read\n<parameter=path>\na.txt\n<parameter=offset>\n600\n</parameter>'}
        self.assertEqual(self.recover(leaked), {'action': 'read', 'path': 'a.txt', 'offset': 600})

    def test_unknown_or_already_present_names_are_left_untouched(self):
        content = {'action': 'read', 'path': 'x\n<parameter=path>\ny'}
        self.assertEqual(self.recover(content), content)
        unknown = {'action': 'read\n<parameter=colour>\nred'}
        self.assertEqual(self.recover(unknown), unknown)

    def test_tag_inside_a_line_is_text_not_a_parameter(self):
        text = {'action': 'see <parameter=path> here'}
        self.assertEqual(self.recover(text), text)

    def test_tool_calls_in_a_message_are_recovered_against_their_schema(self):
        from tools.tool_call_recovery import recover_tool_calls
        message = {'tool_calls': [{'function': {'name': 'file_ops',
                                                'arguments': {'action': 'read\n<parameter=path>\nb.txt'}}}]}
        tools = [{'function': {'name': 'file_ops', 'parameters': self.PARAMETERS}}]
        self.assertTrue(recover_tool_calls(message, tools))
        self.assertEqual(message['tool_calls'][0]['function']['arguments'], {'action': 'read', 'path': 'b.txt'})


if __name__ == '__main__':
    unittest.main()
