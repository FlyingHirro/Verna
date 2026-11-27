"""A call identical to the two calls just before it is not run a third time.

Small models fall into loops (re-reading the same page, re-running the same
search). The third consecutive identical call in a turn returns a blocked
result pointing back at the earlier one instead of executing again; polling
and screen observation stay repeatable, and a new turn starts fresh.
"""
import unittest
from unittest.mock import patch

from App.verna_core import VernaCore
from tools import tool_result


class RepeatGuardTests(unittest.TestCase):
    def setUp(self):
        self.core = VernaCore(None, persistir=False)

    def run_call(self, name, args):
        self.core._executar_chamadas([(name, dict(args))])
        return tool_result.normalize(self.core.historico[-1]['content'])

    def test_third_identical_consecutive_call_is_not_run(self):
        statuses = [self.run_call('calculate', {'expression': '2 + 2'})['status'] for _ in range(3)]
        self.assertEqual(statuses, ['ok', 'ok', 'blocked'])
        message = tool_result.normalize(self.core.historico[-1]['content'])['error']['message']
        self.assertIn('not run again', message.lower())

    def test_blocked_repeat_of_a_failing_call_carries_the_real_error(self):
        missing = {'action': 'read', 'path': 'C:/definitely/missing/verna-file.txt'}
        statuses = [self.run_call('file_ops', missing)['status'] for _ in range(3)]
        self.assertEqual(statuses[2], 'blocked')
        message = tool_result.normalize(self.core.historico[-1]['content'])['error']['message']
        self.assertIn('failed with', message)
        self.assertIn('verna-file.txt', message)

    def test_identical_calls_in_one_batch_count_too(self):
        self.core._executar_chamadas([('calculate', {'expression': '1 + 1'}) for _ in range(3)])
        statuses = [tool_result.normalize(m['content'])['status'] for m in self.core.historico[-3:]]
        self.assertEqual(statuses, ['ok', 'ok', 'blocked'])

    def test_a_different_call_in_between_resets_the_streak(self):
        sequence = [{'expression': '2 + 2'}, {'expression': '2 + 2'}, {'expression': '3 + 3'}, {'expression': '2 + 2'}]
        self.assertEqual([self.run_call('calculate', args)['status'] for args in sequence], ['ok'] * 4)

    def test_polling_tools_stay_repeatable(self):
        with patch('App.verna_core.dispatch', return_value='{"running": true}'):
            statuses = [self.run_call('process_session', {'action': 'poll', 'session_id': 's1'})['status']
                        for _ in range(4)]
        self.assertEqual(statuses, ['ok'] * 4)

    def test_a_new_turn_starts_a_fresh_window(self):
        for _ in range(2):
            self.run_call('calculate', {'expression': '5 + 5'})
        self.core._reset_repeat_window()
        self.assertEqual(self.run_call('calculate', {'expression': '5 + 5'})['status'], 'ok')


from tests.inference_isolation import isolate_module
isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
