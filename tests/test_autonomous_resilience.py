"""Unattended autonomous runs recover from transport, model and approval failures instead of stopping."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from App import runtime_harness
from App.verna_core import VernaCore, ContextWindowFull, MAX_VAZIAS_AUTONOMO, ESPERAS_FALHA_CHAT, MAX_VAZIAS_CHAT
from tools import action_log, execution_control as execution, model_config
from tools import tool_result
from tools.llamacpp_backend.openai_stream import StreamProtocolError, ToolCallTruncated


TOOLS = [{'type': 'function', 'function': {'name': 'read_file', 'parameters': {
    'type': 'object', 'properties': {'path': {'type': 'string'}}, 'required': ['path']}}}]
CALL = {'message': {'role': 'assistant', 'content': '', 'tool_calls': [
    {'function': {'name': 'read_file', 'arguments': {'path': 'a.py'}}}]}, 'done_reason': 'stop'}
STRUCTURED = StreamProtocolError("{'type': 'structured_output_failed', 'message': 'model did not return valid JSON'}")


def response(name=None, args=None, text='Done'):
    return {'message': {'role': 'assistant', 'content': '' if name else text,
                        **({'tool_calls': [{'function': {'name': name, 'arguments': args}}]} if name else {})}}


def finish(resumo='All done'):
    return response('concluir_tarefa_autonoma', {'resumo': resumo, 'status': 'incomplete'})


class TransportRecovery(unittest.TestCase):
    def setUp(self):
        self.core = VernaCore(None, persistir=False)
        self.payload = {'model': 'local', 'messages': [{'role': 'user', 'content': 'work'}],
                        'tools': TOOLS, 'think': 'xhigh', 'options': {'num_predict': 32768}}

    def test_a_json_mode_structured_output_failure_retries_on_native(self):
        modes = []

        def respond(payload, timeout):
            modes.append(self.core._json_tool_mode)
            if len(modes) == 1:
                raise StreamProtocolError('Incomplete/malformed tool JSON; no calls released')
            if len(modes) == 2:
                raise STRUCTURED
            return CALL
        with patch.object(self.core, '_consultar_modelo_streaming', side_effect=respond), \
                patch('builtins.print') as log:
            self.assertEqual(self.core._consultar_com_recuperacao(copy.deepcopy(self.payload), 10), CALL)
        self.assertEqual(modes, [False, True, False])
        logged = ' '.join(str(call.args[0]) for call in log.call_args_list)
        self.assertIn('malformed tool JSON', logged)
        self.assertIn('structured_output_failed', logged)

    def test_switching_back_and_forth_does_not_keep_doubling_the_budget(self):
        budgets = []

        def respond(payload, timeout):
            budgets.append(payload['options']['num_predict'])
            raise STRUCTURED
        with patch.object(self.core, '_consultar_modelo_streaming', side_effect=respond), \
                patch('builtins.print'), self.assertRaises(StreamProtocolError):
            self.core._consultar_com_recuperacao(copy.deepcopy(self.payload), 10)
        self.assertEqual(budgets, [32768, 65536, 65536])


class ChatModeRecovery(unittest.TestCase):
    """Chat turns get a lighter version of the autonomous recovery instead of ending on the first failure."""

    def setUp(self):
        self.core = VernaCore(None, persistir=False)
        self.waits = []
        for patcher in (patch.object(self.core, '_preparar_toolkit'),
                        patch('App.verna_core.execution.wait', side_effect=lambda event, seconds: self.waits.append(seconds)),
                        patch('builtins.print')):
            patcher.start()
            self.addCleanup(patcher.stop)

    def ask(self, replies):
        with patch.object(self.core, '_consultar_com_recuperacao', side_effect=replies) as request:
            return self.core.enviar_mensagem('Hello'), request.call_count

    def test_a_dropped_connection_is_retried_after_a_short_wait(self):
        answer, calls = self.ask([ConnectionError('reset'), ConnectionError('reset'), response(text='Hi')])
        self.assertEqual(answer, 'Hi')
        self.assertEqual(calls, 3)
        self.assertEqual(self.waits, list(ESPERAS_FALHA_CHAT))
        self.assertFalse(self.core._task_exhausted)

    def test_failures_past_the_retries_end_the_turn_in_english(self):
        answer, calls = self.ask([ConnectionError('reset')] * (len(ESPERAS_FALHA_CHAT) + 1))
        self.assertEqual(calls, len(ESPERAS_FALHA_CHAT) + 1)
        self.assertTrue(answer.startswith('Error talking to the model:'), answer)

    def test_a_full_context_window_is_not_retried(self):
        answer, calls = self.ask([ContextWindowFull('no room'), response(text='never')])
        self.assertEqual(calls, 1)
        self.assertEqual(self.waits, [])
        self.assertIn('no room', answer)

    def test_a_rejected_call_is_explained_to_the_model_before_giving_up(self):
        rejected = {'message': {'role': 'assistant', 'content': ''},
                    'tool_protocol_error': 'path: required property missing'}
        answer, calls = self.ask([rejected, response(text='Fixed')])
        self.assertEqual(answer, 'Fixed')
        notes = [m['content'] for m in self.core.historico if str(m.get('content', '')).startswith('[Runtime]')]
        self.assertTrue(any('path: required property missing' in note for note in notes), notes)

    def test_empty_replies_stop_after_the_notes_run_out(self):
        empty = {'message': {'role': 'assistant', 'content': ''}}
        answer, calls = self.ask([empty] * (MAX_VAZIAS_CHAT + 1))
        self.assertEqual(calls, MAX_VAZIAS_CHAT + 1)
        self.assertIn('no valid tool calls', answer)
        self.assertTrue(self.core._task_exhausted)


class RecoverySettings(unittest.TestCase):
    def setUp(self):
        self.core = VernaCore(None, persistir=False)
        self.payload = {'model': 'local', 'messages': [{'role': 'user', 'content': 'work'}],
                        'tools': TOOLS, 'options': {'num_predict': 4096}}
        patcher = patch('builtins.print')
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_tool_call_cut_at_the_output_limit_is_a_note_not_a_transport_switch(self):
        with patch.object(self.core, '_consultar_modelo_streaming', side_effect=ToolCallTruncated(4096)) as call:
            body = self.core._consultar_com_recuperacao(copy.deepcopy(self.payload), 10)
        self.assertEqual(call.call_count, 1)
        self.assertFalse(self.core._json_tool_mode)
        self.assertIn('cut off at the output limit (4096 tokens)', body['tool_protocol_error'])
        self.assertIn('append', body['tool_protocol_error'])

    def test_safe_sampling_and_json_mode_end_after_clean_rounds(self):
        from App.verna_core import SAFE_MODE_CLEAN_ROUNDS, JSON_MODE_CLEAN_ROUNDS
        self.core._native_safe_mode = True
        with patch.object(self.core, '_consultar_modelo_streaming', return_value=CALL):
            for _ in range(SAFE_MODE_CLEAN_ROUNDS):
                self.core._consultar_com_recuperacao(copy.deepcopy(self.payload), 10)
        self.assertFalse(self.core._native_safe_mode)
        self.core._json_tool_mode = True
        with patch.object(self.core, '_consultar_modelo_streaming', return_value=CALL):
            for _ in range(JSON_MODE_CLEAN_ROUNDS - 1):
                self.core._consultar_com_recuperacao(copy.deepcopy(self.payload), 10)
            self.assertTrue(self.core._json_tool_mode)
            self.core._consultar_com_recuperacao(copy.deepcopy(self.payload), 10)
        self.assertFalse(self.core._json_tool_mode)


class AutonomousLoop(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        audit = patch.object(action_log, 'DB_PATH', Path(temp.name) / 'actions.sqlite3')
        audit.start()
        self.addCleanup(audit.stop)
        self.core = VernaCore(None, persistir=False, confirm=lambda *_: True)
        self.core._project_folder = temp.name
        for target in (patch.object(self.core, '_preparar_toolkit'), patch('builtins.print'),
                       patch.object(execution, 'wait', return_value=False)):
            target.start()
            self.addCleanup(target.stop)

    def run_with(self, replies):
        with patch.object(self.core, '_consultar_com_recuperacao', side_effect=replies) as request:
            answer = self.core.enviar_mensagem_autonoma('Build it')
        return answer, request

    def test_inference_errors_back_off_and_the_run_continues(self):
        answer, request = self.run_with([STRUCTURED, ValueError('stream ended'), finish('Finished overnight')])
        self.assertIn('Finished overnight', answer)
        self.assertEqual(request.call_count, 3)
        self.assertGreaterEqual(execution.wait.call_count, 2)

    def test_empty_and_rejected_replies_are_fed_back_instead_of_ending_the_run(self):
        rejected = {'message': {'role': 'assistant', 'content': ''}, 'tool_protocol': 'json',
                    'tool_protocol_error': "Invalid arguments for file_ops: edits.0: 'path' was unexpected"}
        empty = {'message': {'role': 'assistant', 'content': ''}}
        answer, _ = self.run_with([rejected, empty, {}, finish('Recovered')])
        self.assertIn('Recovered', answer)
        notes = [m['content'] for m in self.core.historico if m.get('role') == 'user']
        self.assertTrue(any("'path' was unexpected" in note for note in notes))
        self.assertTrue(any('empty and nothing ran' in note for note in notes))

    def test_a_long_empty_streak_still_ends(self):
        empty = {'message': {'role': 'assistant', 'content': ''}}
        _, request = self.run_with([empty] * MAX_VAZIAS_AUTONOMO)
        self.assertTrue(self.core._task_exhausted)
        self.assertEqual(request.call_count, MAX_VAZIAS_AUTONOMO)

    def test_polling_a_long_build_is_not_a_repeat_loop(self):
        poll = response('process_session', {'session_id': 's1', 'action': 'poll', 'yield_time_ms': 10000})
        running = tool_result.dumps({'session_id': 's1', 'running': True, 'stdout': 'compiling'})
        with patch.object(self.core, '_executar_uma_chamada', return_value=running) as run:
            answer, request = self.run_with([poll] * 15 + [finish('Built')])
        self.assertIn('Built', answer)
        self.assertEqual(run.call_count, 15)  # Every poll ran; none was refused as a repeat.
        self.assertFalse(any('Not run' in str(m.get('content')) for m in self.core.historico))

    def test_identical_non_polling_calls_still_end_the_run(self):
        read = response('read_file', {'path': 'a.py'})
        with patch.object(self.core, '_executar_uma_chamada', return_value=tool_result.dumps('same')):
            answer, _ = self.run_with([read] * 20)
        self.assertIn('same call was repeated', answer)

    def test_the_recovery_budget_refills_after_a_successful_batch(self):
        self.core._autonomous_mode = True
        self.core._autonomous_stall_resets = 4
        with patch.object(self.core, '_executar_uma_chamada', return_value=tool_result.dumps('fine')):
            self.core._executar_chamadas([('read_file', {'path': 'a.py'})])
        self.assertEqual(self.core._autonomous_stall_resets, 0)

    def test_narration_streak_switches_transport_and_continues(self):
        answer, _ = self.run_with([response(text=f'Working on step {n}') for n in range(5)] + [finish('Done')])
        self.assertIn('Done', answer)
        self.assertTrue(self.core._native_safe_mode)

    def test_failed_tool_streaks_get_recovery_notes_before_stopping(self):
        calls = [response('calculate', {'expression': f'{n}/0'}) for n in range(6)] + [finish('Gave up honestly')]
        with patch.object(self.core, '_consultar_com_recuperacao', side_effect=calls), \
                patch('App.verna_core.dispatch', return_value='{"error": {"message": "boom"}}'):
            answer = self.core.enviar_mensagem_autonoma('Build it')
        self.assertIn('Gave up honestly', answer)
        self.assertTrue(any('[Runtime recovery 1/' in m.get('content', '') for m in self.core.historico))


class UnansweredApprovals(unittest.TestCase):
    def setUp(self):
        self.core = VernaCore(None, persistir=False)

    def expire(self, *_args):
        raise execution.OperationStopped('timeout')

    def test_an_expired_approval_declines_in_autonomous_mode(self):
        self.core._autonomous_mode = True
        self.assertIsNone(self.core._ask_unattended(self.expire, 'run_command', {}))

    def test_an_expired_approval_still_stops_a_chat_turn(self):
        self.core._autonomous_mode = False
        with self.assertRaises(execution.OperationStopped):
            self.core._ask_unattended(self.expire, 'run_command', {})

    def test_a_real_cancel_still_stops_an_autonomous_run(self):
        self.core._autonomous_mode = True
        self.core._cancelar_autonomo.set()
        with self.assertRaises(execution.OperationStopped):
            self.core._ask_unattended(self.expire, 'run_command', {})

    def test_the_turns_own_deadline_still_stops_it(self):
        self.core._autonomous_mode = True
        with execution.scope(execution.ExecutionControl(timeout=60)) as control:
            control.deadline = 0
            with self.assertRaises(execution.OperationStopped):
                self.core._ask_unattended(self.expire, 'run_command', {})


class AutonomousPermission(unittest.TestCase):
    def test_autonomous_runs_respect_explicit_level(self):
        from tools import permissions
        for level in ('ask', 'trusted_project', 'yolo', 'full_access'):
            self.assertEqual(permissions.autonomous_level(level), permissions.normalize(level))
        self.assertEqual(permissions.autonomous_level('read_only'), permissions.READ_ONLY)
        with patch.object(permissions, 'get_level', return_value=permissions.ASK):
            self.assertEqual(permissions.autonomous_level(None), permissions.ASK)
        with patch.object(permissions, 'get_level', return_value=permissions.READ_ONLY):
            self.assertEqual(permissions.autonomous_level(None), permissions.READ_ONLY)
            self.assertEqual(permissions.autonomous_level("yolo"), permissions.READ_ONLY)


class AutonomousDeadline(unittest.TestCase):
    def test_autonomous_turns_use_their_own_week_long_deadline(self):
        self.assertIn('enviar_mensagem_autonoma', runtime_harness.AUTONOMOUS_TURNS)
        self.assertEqual(model_config.TIMEOUTS['autonomous_task'][1], 7 * 86400)
        seen = []
        real = runtime_harness.model_timeout

        def spy(key):
            seen.append(key)
            return real(key)
        core = VernaCore(None, persistir=False)
        with patch.object(runtime_harness, 'model_timeout', side_effect=spy), \
                patch.object(core, '_preparar_toolkit'), patch('builtins.print'), \
                patch.object(core, '_consultar_com_recuperacao', return_value=finish()):
            core.enviar_mensagem_autonoma('Build it')
        self.assertIn('autonomous_task', seen)
        self.assertNotIn('task', seen)


from tests.inference_isolation import isolate_module  # noqa: E402

isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
