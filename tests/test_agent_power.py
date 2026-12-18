"""Behavioral checks for plans, parallel reads and completion recovery."""
import copy
import json
from pathlib import Path
import tempfile
import threading
import sys
import unittest
from unittest.mock import Mock, patch

from App.verna_core import VernaCore
from tools import action_log, execution_control as execution, tool_result, process_session, operation_guard
from tools.registry import dispatch


def response(name=None, args=None, text='Done'):
    return {'message': {'role': 'assistant', 'content': '' if name else text,
                        **({'tool_calls': [{'function': {'name': name, 'arguments': args}}]} if name else {})}}


class AgentPowerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        audit = patch.object(action_log, 'DB_PATH', self.root / 'actions.sqlite3')
        audit.start()
        self.addCleanup(audit.stop)
        self.core = VernaCore(None, persistir=False, confirm=lambda *_: True)
        self.core._project_folder = str(self.root)

    def test_read_batch_overlaps_inherits_control_and_preserves_call_id_order(self):
        barrier = threading.Barrier(2)
        control = execution.ExecutionControl()
        seen = []
        def read(name, args):
            self.assertIs(execution.current(), control)
            seen.append(args['path'])
            barrier.wait(timeout=2)  # Sequential execution cannot pass this.
            return tool_result.dumps(args['path'])
        calls = [{'id': 'first', 'function': {'name': 'file_ops', 'arguments': {'action': 'read', 'path': 'a'}}},
                 {'id': 'second', 'function': {'name': 'file_ops', 'arguments': {'action': 'read', 'path': 'b'}}}]
        self.core._append_tool_request({'role': 'assistant', 'tool_calls': calls})
        with execution.scope(control), patch.object(self.core, '_executar_uma_chamada', side_effect=read):
            self.core._executar_chamadas([('file_ops', c['function']['arguments']) for c in calls])
        results = self.core.historico[-2:]
        self.assertEqual([m['tool_call_id'] for m in results], ['first', 'second'])
        self.assertTrue(all(tool_result.normalize(m['content'])['ok'] for m in results))
        self.assertEqual(len(seen), 2)
        self.assertEqual(len(action_log.list_actions()), 2)

    def test_mutations_and_stateful_tools_are_sequential_barriers(self):
        order = []
        def run(name, args):
            order.append((name, args.get('action')))
            return 'observed'
        calls = [('file_ops', {'action': 'read', 'path': 'one'}),
                 ('file_ops', {'action': 'write', 'path': 'one', 'text': 'new'}),
                 ('browser', {'action': 'inspect', 'session': 'existing'}),
                 ('file_ops', {'action': 'read', 'path': 'one'})]
        with patch.object(self.core, '_executar_uma_chamada', side_effect=run), \
             patch.object(self.core._runtime_harness, 'parallel_reads') as parallel:
            self.core._executar_chamadas(calls)
        parallel.assert_not_called()
        self.assertEqual(order, [(n, a['action']) for n, a in calls])

    def test_plan_survives_compaction_without_becoming_system_instructions(self):
        plan = {'plan': [{'step': 'Inspect files', 'status': 'completed'},
                         {'step': 'Verify changes', 'status': 'in_progress'}]}
        result = self.core._executar_uma_chamada('update_plan', plan)
        self.assertTrue(tool_result.normalize(result)['ok'], result)
        self.core.max_historico_tokens = 1500
        self.core._mensagem_tarefa = {'role': 'user', 'content': 'Original task and constraints'}
        self.core.historico.extend([{'role': 'user', 'content': 'old ' * 4000}, self.core._mensagem_tarefa])
        self.core._podar_historico()
        self.core._podar_historico()
        contexts = [m for m in self.core.historico if m.get('_plan_context')]
        self.assertEqual(len(contexts), 1)
        self.assertEqual(contexts[0]['role'], 'user')
        self.assertIn('Verify changes', self.core._completion_error())
        self.assertIn(self.core._mensagem_tarefa, self.core.historico)

    def test_invalid_plan_does_not_replace_valid_state(self):
        self.core._executar_uma_chamada('update_plan', {'plan': [{'step': 'Inspect', 'status': 'pending'}]})
        before = copy.deepcopy(self.core._plan)
        # Duplicate steps are invalid. (Two in_progress steps became valid on 2026-12-01:
        # refusing them cost a round and taught the model to work one step per round.)
        result = self.core._run_recorded_tool('update_plan', {}, lambda: self.core._executar_uma_chamada(
            'update_plan', {'plan': [{'step': 'A', 'status': 'in_progress'}, {'step': 'A', 'status': 'pending'}]}))
        self.assertFalse(tool_result.normalize(result)['ok'])
        self.assertEqual(self.core._plan, before)

    def test_normal_answer_finishes_without_forced_artifact_verification(self):
        path = self.root / 'note.txt'
        replies = [response('file_ops', {'action': 'write', 'path': str(path), 'text': 'verified content'}),
                   response(text='Final result')]
        with patch.object(self.core, '_preparar_toolkit'), \
             patch.object(self.core, '_consultar_com_recuperacao', side_effect=replies) as request, \
             patch.object(self.core, '_completion_error', side_effect=AssertionError('Normal mode must not gate completion')):
            answer = self.core.enviar_mensagem('Write and verify the note')
        self.assertEqual(answer, 'Final result')
        self.assertEqual(request.call_count, 2)
        self.assertFalse(self.core._task_exhausted)
        self.assertEqual(path.read_text(), 'verified content')
        self.assertFalse(any(m.get('_completion_feedback') for m in self.core.historico))

    def test_normal_answer_finishes_with_pending_plan(self):
        replies = [response('update_plan', {'plan': [{'step': 'Unfinished work', 'status': 'pending'}]})]
        replies.append(response(text='Final answer'))
        with patch.object(self.core, '_preparar_toolkit'), \
             patch.object(self.core, '_consultar_com_recuperacao', side_effect=replies) as request:
            answer = self.core.enviar_mensagem('Do substantial work')
        self.assertEqual(answer, 'Final answer')
        self.assertFalse(self.core._task_exhausted)
        self.assertEqual(request.call_count, 2)
        self.assertFalse(any(m.get('_completion_feedback') for m in self.core.historico))

    def test_new_turn_drops_previous_task_plan(self):
        self.core._plan = {'plan': [{'step': 'Old pending work', 'status': 'pending'}]}
        self.core._podar_historico()
        with patch.object(self.core, '_preparar_toolkit'), \
             patch.object(self.core, '_consultar_com_recuperacao', return_value=response(text='Hello')):
            self.assertEqual(self.core.enviar_mensagem('Hello'), 'Hello')
        self.assertIsNone(self.core._plan)
        self.assertFalse(any(m.get('_plan_context') for m in self.core.historico))

    def test_discovery_query_and_exact_names_honor_integration_allowlist(self):
        core = VernaCore(None, persistir=False, tool_allowlist={'load_tools', 'file_ops'})
        result = core._executar_uma_chamada('load_tools', {'query': 'file', 'limit': 8})
        self.assertEqual(tool_result.payload(result)['loaded'], ['file_ops'])
        with self.assertRaises(ValueError):
            core._executar_uma_chamada('load_tools', {'names': ['run_command']})
        self.assertEqual(core._loaded_tools, {'file_ops'})

    def test_registry_rejects_invalid_nested_arguments_before_execution(self):
        with patch.dict('tools.registry._DISPATCH', {'file_ops': Mock()}) as registry:
            result = dispatch('file_ops', {'action': 'edit', 'path': 'unopened', 'edits': [{'find': 'x', 'replacement': 3}]})
            registry['file_ops'].assert_not_called()
        self.assertFalse(tool_result.normalize(result)['ok'])

    def test_project_shell_defaults_do_not_change_global_cwd(self):
        import os
        before = os.getcwd()
        prepared = self.core._project_arguments('run_command', {'command': 'pwd'})
        self.assertEqual(prepared['cwd'], str(self.root))
        self.assertEqual(os.getcwd(), before)

    def test_programmatic_chat_supplies_and_preserves_actual_execution_environment(self):
        self.core._preparar_toolkit('Inspect the task file')
        self.core.max_historico_tokens = 1500
        self.core.historico.append({'role': 'user', 'content': 'old ' * 4000})
        self.core._podar_historico()
        environments = [m for m in self.core.historico if m.get('_execution_context')]
        self.assertEqual(len(environments), 1)
        self.assertIn(json.dumps(str(self.root)), environments[0]['content'])
        self.assertIn(Path(sys.executable).as_posix(), environments[0]['content'])

    def test_repeated_failed_batches_stop_with_real_blocker(self):
        failure = response('file_ops', {'action': 'read', 'path': 'missing.txt'})
        with patch.object(self.core, '_preparar_toolkit'), \
             patch.object(self.core, '_consultar_com_recuperacao', side_effect=lambda *_a, **_kw: copy.deepcopy(failure)) as request:
            answer = self.core.enviar_mensagem('Read the task file')
        self.assertTrue(answer.startswith('Task incomplete:'), answer)
        self.assertIn('Repeated tool failures', answer)
        self.assertEqual(request.call_count, 5)

    def test_autonomous_completion_still_checks_pending_work(self):
        replies = [response('concluir_tarefa_autonoma', {'resumo': 'Done'}),
                   response('concluir_tarefa_autonoma', {'resumo': 'Verified result'})]
        with patch.object(self.core, '_preparar_toolkit'), \
             patch.object(self.core, '_consultar_com_recuperacao', side_effect=replies) as request, \
             patch.object(self.core, '_completion_error', side_effect=['Pending verification', None]) as check:
            answer = self.core.enviar_mensagem_autonoma('Complete the task')
        self.assertEqual(answer, 'Verified result')
        self.assertEqual(request.call_count, 2)
        self.assertEqual(check.call_count, 2)
        self.assertTrue(any('Pending verification' in m.get('content', '')
                            for m in self.core.historico if m.get('role') == 'tool'))

    def test_autonomous_repeat_detection_ignores_transport_call_ids(self):
        count = 0
        def repeated(*_args, **_kwargs):
            nonlocal count
            count += 1
            reply = response('calculate', {'expression': '1+1'})
            reply['message']['tool_calls'][0]['id'] = f'new-transport-id-{count}'
            return reply
        with patch.object(self.core, '_preparar_toolkit'), \
             patch.object(self.core, '_consultar_com_recuperacao', side_effect=repeated), \
             patch.object(self.core, '_executar_chamadas', return_value=None) as run:
            answer = self.core.enviar_mensagem_autonoma('Calculate one expression')
        from App.verna_core import MAX_REPETICOES_AUTONOMO, REPEAT_LIMIT
        self.assertTrue(self.core._task_exhausted)
        # Repeats past REPEAT_LIMIT are told "not run" and the run continues; only a long streak ends it.
        self.assertEqual(count, MAX_REPETICOES_AUTONOMO)
        self.assertEqual(run.call_count, REPEAT_LIMIT)
        self.assertIn('repeated', answer)
        self.assertTrue(any('Not run: this exact call' in m.get('content', '')
                            for m in self.core.historico if m.get('role') == 'tool'))

    def test_cleanup_error_still_releases_turn_ownership(self):
        # A cancelled or timed-out turn reaps its commands in cleanup (B75); a failing
        # reap must not leave the turn's ownership stuck.
        def cancel_mid_turn(*args, **kwargs):
            self.core._cancelar_autonomo.set()  # the user stops the turn while it runs
            return response()
        with patch.object(self.core, '_preparar_toolkit'), \
             patch.object(self.core, '_consultar_com_recuperacao', side_effect=cancel_mid_turn), \
             patch('tools.process_session.close_sessions', side_effect=OSError('cleanup failure')):
            with self.assertRaisesRegex(OSError, 'cleanup failure'):
                self.core.enviar_mensagem('Hello')
        self.assertTrue(self.core._execution.closed.is_set())
        self.assertTrue(self.core._turn_lock.acquire(blocking=False))
        self.core._turn_lock.release()

    def test_async_exit_must_be_inspected_and_unrelated_success_cannot_hide_failure(self):
        control = execution.ExecutionControl()
        args = {'argv': [sys.executable, '-c', 'import time; time.sleep(.1); raise SystemExit(7)'],
                'cwd': str(self.root), 'yield_time_ms': 0}
        def call(name, values):
            return self.core._run_recorded_tool(name, values,
                lambda: self.core._executar_uma_chamada(name, values))
        with execution.scope(control):
            self.addCleanup(lambda: process_session.close_sessions(control))
            started = tool_result.payload(call('run_command', args))
            session = process_session._sessions[started['session_id']]
            self.assertTrue(session.finished.wait(3))
            self.assertIn('not yet inspected', self.core._completion_error())
            poll = call('process_session', {'session_id': session.id, 'action': 'poll', 'yield_time_ms': 0})
            self.assertEqual(tool_result.normalize(poll)['status'], 'error')
            self.assertIn('Unresolved', self.core._completion_error())
            call('run_command', {'argv': [sys.executable, '-c', 'print("unrelated")'], 'cwd': str(self.root)})
            self.assertIn('Unresolved', self.core._completion_error())
            # An explicit expected exit code changes the interpretation of this
            # same command; the real exit code remains available in the result.
            corrected = call('run_command', {**args, 'expected_exit_codes': [7], 'yield_time_ms': 1000})
            self.assertTrue(tool_result.normalize(corrected)['ok'], corrected)
            self.assertIsNone(self.core._completion_error())

    def test_running_command_leaves_browser_state_and_files_usable_until_terminated(self):
        control = execution.ExecutionControl()
        args = {'argv': [sys.executable, '-c', 'import time; time.sleep(30)'],
                'cwd': str(self.root), 'yield_time_ms': 0}
        with execution.scope(control):
            self.addCleanup(lambda: process_session.close_sessions(control))
            started = tool_result.payload(self.core._executar_uma_chamada('run_command', args))
            with operation_guard.guard('browser', {'action': 'inspect', 'session': 'fixture'}, {}) as verify:
                verify()
            # A yielded command (a dev server, a watcher) must not block reading project files.
            with operation_guard.guard('file_ops', {'action': 'read', 'path': str(self.root/'note.txt')}, {}):
                pass
            stopped = self.core._executar_uma_chamada('process_session',
                {'action': 'terminate', 'session_id': started['session_id'], 'yield_time_ms': 0})
            self.assertTrue(tool_result.normalize(stopped)['ok'], stopped)
            self.assertEqual(process_session.active_sessions(), [])

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
