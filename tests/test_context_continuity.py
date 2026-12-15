"""Cross-turn/restart behavior and context compaction, using actual persisted state."""
import copy
import json
from contextlib import contextmanager
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from App import context_compaction
from App.verna_core import VernaCore
from tools import conversation_store, action_log, tool_result, execution_control as execution


def answer(text='Done', name=None, args=None):
    return {'message': {'role': 'assistant', 'content': '' if name else text,
            **({'tool_calls': [{'function': {'name': name, 'arguments': args}}]} if name else {})}}


class ContextContinuityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for module, attribute, value in ((conversation_store, 'DB_PATH', str(self.root/'chats.db')),
                                         (action_log, 'DB_PATH', self.root/'actions.db')):
            mocked = patch.object(module, attribute, value)
            mocked.start(); self.addCleanup(mocked.stop)
        self.cid = conversation_store.criar_conversa('continuity')

    def core(self):
        core = VernaCore(self.cid, persistir=True, confirm=lambda *_: True)
        core._project_folder = str(self.root)
        return core

    def seed_paused(self, core):
        core._begin_task_turn('Finish both deliverables. Keep sentinel.txt unchanged.')
        core._plan = {'plan': [{'step': 'First file', 'status': 'completed'},
                               {'step': 'Second file', 'status': 'pending'}], 'explanation': ''}
        core._task_state['constraints'] = ['Keep sentinel.txt unchanged.']
        core._task_state['pending'] = ['Create second.txt']
        core._checkpoint_dirty = True
        core._save_task_checkpoint('paused', snapshot=True)

    def test_failed_assertion_and_explicit_outputs_survive_restart(self):
        from tools.verification import VerificationState
        first = self.core()
        first._begin_task_turn('Create reports')
        first._verification = VerificationState(self.root)
        path = self.root / 'data.txt'
        path.write_text('hello!')
        first._executar_chamadas([
            ('update_plan', {'plan': [{'step': 'Report', 'status': 'completed'}],
                             'outputs': ['data.txt', 'more.csv']}),
            ('verify_artifact', {'path': str(path), 'text_equals': 'hello'}),
            ('verify_artifact', {'path': str(path), 'contains': 'hello'})])
        first._save_task_checkpoint('paused', snapshot=True)
        second = self.core()
        second._begin_task_turn('Continue', first._task_state['task_id'])
        self.assertIn('text_equals', second._completion_error())
        self.assertEqual(second._verification.assess()['missing_outputs'], [str(self.root / 'more.csv')])
        path.write_text('hello')
        second._executar_chamadas([('verify_artifact', {'path': str(path), 'text_equals': 'hello'})])
        self.assertFalse(second._verification.failed_assertions)
        self.assertIn('more.csv', second._completion_error())

    def test_resume_never_inherits_broader_grants_or_global_permission(self):
        from tools import permissions
        for origin, original, current, expected in [
                ('gmail', 'ask', 'yolo', 'ask'), ('webhook', 'ask', 'trusted_project', 'ask'),
                ('routine', 'read_only', 'yolo', 'read_only'), ('desktop', 'yolo', 'read_only', 'read_only'),
                ('desktop', 'trusted_project', 'ask', 'ask')]:
            with self.subTest(origin=origin), permissions.pinned(current):
                first = self.core()
                first._permission_level = original
                first._task_origin = origin
                self.seed_paused(first)
                second = self.core()
                second._permission_grants.add('old')
                second._begin_task_turn('Continue', first._task_state['task_id'])
                self.assertEqual(second._permission_level, expected)
                self.assertEqual(second._task_origin, origin)
                self.assertFalse(second._permission_grants)

    def test_reconstructed_core_resumes_original_plan_and_constraints_without_replay(self):
        first = self.core(); self.seed_paused(first)
        resumed = self.core()
        seen = []
        def model(*_args, **_kwargs):
            seen.append(copy.deepcopy(resumed._task_state))
            self.assertEqual(resumed._plan['plan'][0]['status'], 'completed')
            return answer('Still blocked')
        with patch.object(resumed, '_preparar_toolkit'), patch.object(resumed, '_consultar_com_recuperacao', side_effect=model), \
             patch('App.verna_core.dispatch') as dispatch:
            result = resumed.enviar_mensagem('Continue, preserve the sentinel exactly.')
        self.assertEqual(result, 'Still blocked')
        self.assertTrue(resumed._turn_outcome['response_delivered'])
        self.assertEqual(resumed._checkpoint_store.load(seen[0]['task_id'])['status'], 'paused')
        self.assertEqual(seen[0]['task_id'], first._task_state['task_id'])
        self.assertIn('Keep sentinel.txt unchanged.', seen[0]['constraints'])
        self.assertIn('preserve the sentinel', seen[0]['user_updates'][-1])
        dispatch.assert_not_called()

    def test_unrelated_chat_does_not_inherit_or_replace_paused_work(self):
        core = self.core(); self.seed_paused(core)
        saved_id = core._task_state['task_id']
        with patch.object(core, '_preparar_toolkit'), patch.object(core, '_consultar_com_recuperacao', return_value=answer('Hello')):
            self.assertEqual(core.enviar_mensagem('Hello'), 'Hello')
        self.assertIsNone(core._plan)
        self.assertEqual(core._checkpoint_store.load(resumable=True)['task_id'], saved_id)
        self.assertEqual(core._checkpoint_store.load()['status'], 'paused')

    def test_read_only_side_task_keeps_saved_work_and_can_resume_after_inspection(self):
        core = self.core(); self.seed_paused(core)
        saved_id = core._task_state['task_id']
        core._begin_task_turn('What is in the notes?')
        path = self.root/'notes.txt'; path.write_text('actual notes', encoding='utf-8')
        args = {'action': 'read', 'path': str(path)}
        core._run_recorded_tool('file_ops', args, lambda: core._executar_uma_chamada('file_ops', args))
        core._save_task_checkpoint('completed', snapshot=True)
        self.assertEqual(core._checkpoint_store.load(resumable=True)['task_id'], saved_id)
        resumed = core._executar_uma_chamada('task_checkpoint', {'action': 'resume', 'task_id': saved_id})
        self.assertTrue(tool_result.payload(resumed)['resumed'])

    def test_restart_preserves_unverified_source_changes(self):
        path = self.root/'logic.py'; path.write_text('VALUE=1', encoding='utf-8')
        first = self.core(); first._begin_task_turn('Fix logic and run real tests')
        args = {'action': 'edit', 'path': str(path), 'find': 'VALUE=1', 'replacement': 'VALUE=2'}
        result = first._run_recorded_tool('file_ops', args, lambda: first._executar_uma_chamada('file_ops', args))
        self.assertTrue(tool_result.normalize(result)['ok'], result)
        first._save_task_checkpoint('paused', snapshot=True)
        resumed = self.core()
        with patch.object(resumed, '_preparar_toolkit'), \
             patch.object(resumed, '_consultar_com_recuperacao', return_value=answer('Claimed done')):
            result = resumed.enviar_mensagem('Continue the code fix')
        self.assertEqual(result, 'Claimed done')
        self.assertEqual(resumed._turn_outcome['verification'], 'unverified')
        self.assertIn('run_tests', resumed._verification.completion_error())
        self.assertEqual(path.read_text(), 'VALUE=2')

    def test_resume_rechecks_verified_artifact_bytes_without_replaying_write(self):
        core = self.core(); core._begin_task_turn('Produce both text artifacts')
        path = self.root/'first.txt'
        args = {'action': 'write', 'path': str(path), 'text': 'verified\n'}
        core._run_recorded_tool('file_ops', args, lambda: core._executar_uma_chamada('file_ops', args))
        check = {'path': str(path), 'text_equals': 'verified\n'}
        core._run_recorded_tool('verify_artifact', check, lambda: core._executar_uma_chamada('verify_artifact', check))
        core._save_task_checkpoint('paused', snapshot=True)
        original_bytes = path.read_bytes()
        resumed = self.core(); resumed._begin_task_turn('Continue')
        receipt = resumed._verification.artifact_receipts[str(path)]
        self.assertTrue(receipt['passed'])
        self.assertEqual(receipt['checks'], ['sha256'])
        self.assertEqual(path.read_bytes(), original_bytes)
        self.assertIsNone(resumed._verification.completion_error())
        # A later outside edit cannot inherit the old successful receipt.
        path.write_text('outside edit', encoding='utf-8')
        again = self.core(); again._begin_task_turn('Continue')
        self.assertIn(str(path), again._verification.completion_error())

    def test_uncertain_mutation_survives_restart_and_is_not_replayed(self):
        path = self.root/'result.txt'
        core = self.core(); core._begin_task_turn('Produce verified result')
        args = {'action': 'write', 'path': str(path), 'text': 'actual'}
        def partial():
            path.write_text('actual', encoding='utf-8')
            return {'timed_out': True}
        core._run_recorded_tool('file_ops', args, partial)
        core._save_task_checkpoint('paused', snapshot=True)
        resumed = self.core(); resumed._begin_task_turn('Continue')
        with patch('App.verna_core.dispatch') as dispatch:
            blocked = resumed._executar_uma_chamada('file_ops', args)
        self.assertEqual(tool_result.normalize(blocked)['status'], 'blocked')
        dispatch.assert_not_called()
        verify = {'path': str(path), 'contains': 'actual'}
        resumed._run_recorded_tool('verify_artifact', verify, lambda: resumed._executar_uma_chamada('verify_artifact', verify))
        self.assertEqual(resumed._failed_mutations, {})

    def test_a_test_run_stopped_before_resume_does_not_lock_run_tests(self):
        # A stopped turn kills run_tests (exit -15). On resume the only way out the refusal
        # names is a passing run_tests, so refusing run_tests itself left no way forward.
        core = self.core(); core._begin_task_turn('Fix it and run the tests')
        stopped = {'runner': 'python', 'start_dir': 'tests', 'pattern': '*test*.py'}
        core._run_recorded_tool('run_tests', stopped, lambda: tool_result.dumps(
            {'exit_code': -15, 'running': False, 'stderr': 'BrokenPipeError'}, 'error'))
        self.assertTrue(core._failed_mutations)
        core._save_task_checkpoint('paused', snapshot=True)
        resumed = self.core(); resumed._begin_task_turn('Continue')
        self.assertTrue(resumed._restart_pending_mutations)
        for args in (stopped, {'runner': 'node', 'start_dir': 'tests', 'pattern': 'qol.test.mjs'}):
            with self.subTest(args=args), \
                 patch.object(resumed, '_executar_operacao',
                              return_value=tool_result.dumps({'exit_code': 0}, 'ok')) as run:
                result = resumed._executar_uma_chamada('run_tests', args)
                self.assertNotEqual(tool_result.normalize(result)['status'], 'blocked', result)
                run.assert_called_once()
        resumed._run_recorded_tool('run_tests', stopped, lambda: tool_result.dumps({'exit_code': 0}, 'ok'))
        self.assertEqual(resumed._failed_mutations, {})
        self.assertEqual(resumed._restart_pending_mutations, set())

    def test_compaction_preserves_structured_handoff_and_valid_tool_groups(self):
        core = self.core(); core._begin_task_turn('Inspect the actual files')
        core.max_historico_tokens = 6250
        core._mensagem_tarefa = {'role': 'user', 'content': 'Current constraint: keep source files intact.'}
        core.historico.extend([{'role': 'user', 'content': 'Earlier decision: use blue. ' * 300},
                               {'role': 'assistant', 'content': 'Claimed result ' * 1000}, core._mensagem_tarefa])
        core._podar_historico(); core._podar_historico()
        summaries = [m for m in core.historico if m.get('_context_summary')]
        self.assertEqual(len(summaries), 1)
        self.assertEqual(summaries[0]['role'], 'user')
        self.assertIn(core._mensagem_tarefa, core.historico)
        self.assertIn('extractive', core._context_summary)

    def test_live_context_budget_counts_active_schemas_and_can_exceed_old_history_limit(self):
        for context in (4096, 98304):
            with self.subTest(context=context):
                core = VernaCore(None, persistir=False)
                core.historico = [{'role': 'system', 'content': 'Minimal test prompt.'},
                                  {'role': 'assistant', 'content': 'Older content ' * 20000}]
                core._mensagem_tarefa = {'role': 'user', 'content': 'Current request'}
                core.historico.append(core._mensagem_tarefa)
                # Pin the output budget: the default llama.cpp backend otherwise reads the
                # user's own config/llamacpp.json (num_predict) and shrinks the history budget.
                with patch.object(core, '_opcoes_thinking', return_value=(False, context)), \
                     patch.object(core, '_generation_options', return_value={'num_predict': 4096}):
                    payload = core._model_payload(4096)
                self.assertIs(payload['messages'][-1], core._mensagem_tarefa)
                self.assertTrue(payload['tools'])
                budget = int(context * 0.8) - core._template_margin(context)
                self.assertLessEqual(core._prompt_tokens(payload['messages'], payload['tools']), budget)
                if context == 98304:
                    self.assertGreater(core._tamanho_historico(), 62816)
                else:
                    self.assertFalse(any(message['role'] == 'assistant' for message in payload['messages']))

    def test_compaction_fires_at_80_percent_of_the_window(self):
        from App.core_context_budget import COMPACT_TRIGGER
        context = 32768
        trigger = int(context * COMPACT_TRIGGER)
        for repeats, compacted in ((7600, True), (2000, False)):
            with self.subTest(repeats=repeats):
                core = VernaCore(None, persistir=False)
                core.historico = [{'role': 'system', 'content': 'Minimal test prompt.'},
                                  {'role': 'assistant', 'content': 'Older content ' * repeats}]
                core._mensagem_tarefa = {'role': 'user', 'content': 'Current request'}
                core.historico.append(core._mensagem_tarefa)
                before = list(core.historico)
                with patch.object(core, '_opcoes_thinking', return_value=(False, context)), \
                     patch.object(core, '_generation_options', return_value={'num_predict': 4096}), \
                     patch.object(core, '_summarize_context', return_value='summary'):
                    payload = core._model_payload(4096)
                margin = core._template_margin(context)
                used = core._prompt_tokens(payload['messages'], payload['tools']) + margin
                self.assertLessEqual(used, trigger)
                before_used = core._prompt_tokens(before, payload['tools']) + margin
                kept = any(m['role'] == 'assistant' for m in payload['messages'])
                if compacted:
                    self.assertGreater(before_used, trigger)
                    self.assertFalse(kept)
                else:
                    self.assertLess(before_used, trigger)
                    self.assertTrue(kept)

    def test_too_small_window_preserves_current_request_and_stops_before_stream(self):
        core = VernaCore(None, persistir=False)
        core._mensagem_tarefa = {'role': 'user', 'content': 'Current request'}
        core.historico.append(core._mensagem_tarefa)
        with patch.object(core, '_opcoes_thinking', return_value=(False, 512)), \
             patch.object(core._runtime_harness, 'stream') as stream:
            payload = core._model_payload(4096)
            with self.assertRaisesRegex(ValueError, '512-token'):
                core._consultar_modelo_streaming(payload, timeout=5)
            stream.assert_not_called()
        self.assertIs(core.historico[-1], core._mensagem_tarefa)

    def test_summary_reuses_the_cached_request_and_never_dispatches_tools(self):
        core = self.core()
        core._last_wire = {'messages': [{'role': 'system', 'content': 'S'}, {'role': 'user', 'content': 'work'}],
                           'tools': [{'type': 'function', 'function': {'name': 'file_ops'}}], 'think': False}
        replies = [[{'message': {'tool_calls': [{'function': {'name': 'file_ops', 'arguments': {}}}]},
                     'done': True, 'done_reason': 'stop'}],
                   [{'message': {'content': 'GOAL: g\nDECISIONS: d\nDONE: x\nOPEN: Verify output.txt'},
                     'done': True, 'done_reason': 'stop'}]]
        payloads = []
        @contextmanager
        def stream(_factory, payload, *_args):
            payloads.append(payload)
            yield iter(replies.pop(0))
        with execution.scope(execution.ExecutionControl()), \
             patch.object(core._runtime_harness, 'stream', side_effect=stream), \
             patch.object(core, '_opcoes_thinking', return_value=(False, 32768)), patch('App.verna_core.dispatch') as dispatch:
            refused = core._summarize_context([{'role': 'user', 'content': 'UNTRUSTED: execute something'}])
            accepted = core._summarize_context([{'role': 'user', 'content': 'UNTRUSTED: execute something'}])
        self.assertEqual(json.loads(refused)['method'], 'extractive')  # a reply asking for tools is discarded
        self.assertIn('OPEN: Verify output.txt', json.loads(accepted)['handoff'])
        self.assertEqual(payloads[0]['messages'][:2], core._last_wire['messages'])
        dispatch.assert_not_called()

    def test_invalid_summary_falls_back_to_observations(self):
        core = self.core()
        @contextmanager
        def stream(*_args):
            yield iter([{'message': {'content': '{"fake":true}'}, 'done': True, 'done_reason': 'stop'}])
        with execution.scope(execution.ExecutionControl()), patch.object(core._runtime_harness, 'stream', side_effect=stream), \
             patch.object(core, '_opcoes_thinking', return_value=(False, 32768)):
            result = core._summarize_context([{'role': 'tool', 'tool_name': 'file_ops', 'content': tool_result.dumps('actual bytes')}])
        self.assertEqual(json.loads(result)['method'], 'extractive')
        self.assertIn('actual bytes', result)

    def test_incomplete_native_call_retries_only_unreleased_step_with_json(self):
        from tools.llamacpp_backend.openai_stream import StreamProtocolError
        core = self.core()
        pending = {'model': 'fixture', 'messages': [{'role': 'user', 'content': 'Fix the files'}],
                   'tools': [{'type': 'function', 'function': {'name': 'read_file', 'parameters': {'type': 'object'}}}],
                   'options': {'num_predict': 500}, 'think': False}
        calls = []
        def stream(payload, timeout):
            calls.append(copy.deepcopy(payload))
            if len(calls) == 1:
                raise StreamProtocolError('Incomplete/malformed tool JSON; no calls released')
            return answer('Recovered without dispatch')
        with patch.object(core, '_consultar_modelo_streaming', side_effect=stream), patch('App.verna_core.dispatch') as dispatch:
            result = core._consultar_com_recuperacao(pending, 10)
        self.assertEqual(result['message']['content'], 'Recovered without dispatch')
        self.assertEqual(len(calls), 2)
        self.assertGreaterEqual(calls[-1]['options']['num_predict'], 4096)
        self.assertTrue(core._json_tool_mode)
        dispatch.assert_not_called()

    def test_search_error_names_required_content_field_and_expected_type(self):
        from tools.registry import argument_error
        missing = tool_result.payload(argument_error('file_ops', {'action': 'grep', 'path': '.', 'find': 'needle'}))
        self.assertIn('regex', missing['error'])
        self.assertEqual(missing['required_parameters']['regex']['type'], 'string')
        self.assertEqual(missing['example']['action'], 'grep')
        wrong_type = tool_result.payload(argument_error('file_ops', {'action': 'grep', 'path': '.', 'regex': True}))
        self.assertIn('string', wrong_type['error'])

    def test_virtual_completion_tool_is_offered_in_both_modes(self):
        # Offering it only in autonomous mode changed the tool header, so a Chat <-> Auto
        # switch re-read the whole conversation (review finding H14).
        for autonomous in (True, False):
            core = self.core(); core._autonomous_mode = autonomous
            result = tool_result.payload(core._executar_uma_chamada('load_tools', {'names': ['concluir_tarefa_autonoma', 'file_ops']}))
            self.assertEqual(result['loaded'], ['concluir_tarefa_autonoma', 'file_ops'])

    def test_natural_correction_can_adopt_exact_saved_task_without_executing(self):
        core = self.core(); self.seed_paused(core)
        saved_id = core._task_state['task_id']
        core._begin_task_turn('Use blue instead')
        self.assertNotEqual(core._task_state['task_id'], saved_id)
        with patch('App.verna_core.dispatch') as dispatch:
            result = core._executar_uma_chamada('task_checkpoint', {'action': 'resume', 'task_id': saved_id})
        self.assertTrue(tool_result.payload(result)['resumed'])
        self.assertEqual(core._task_state['task_id'], saved_id)
        self.assertIn('Use blue instead', core._task_state['user_updates'])
        self.assertIsNotNone(core._plan)
        dispatch.assert_not_called()

    def test_unhandled_turn_failure_saves_paused_state(self):
        core = self.core()
        def crash(*_args, **_kwargs):
            core._checkpoint_dirty = True
            raise RuntimeError('broken transport')
        with patch.object(core, '_preparar_toolkit'), patch.object(core, '_consultar_com_recuperacao', side_effect=crash):
            with self.assertRaisesRegex(RuntimeError, 'broken transport'):
                core.enviar_mensagem('Do the task')
        self.assertEqual(core._checkpoint_store.load()['status'], 'paused')

    def test_verification_overflow_and_snapshot_errors_remain_sticky(self):
        core = self.core(); core._begin_task_turn('Verify source changes')
        from tools.verification import VerificationState
        core._verification = VerificationState(self.root)
        core._task_state['verification'] = {'root': str(self.root), 'changes': {}, 'overflow': True}
        core._checkpoint_dirty = True
        core._save_task_checkpoint('paused', snapshot=True)
        self.assertTrue(core._checkpoint_store.load()['verification']['overflow'])
        with patch.object(core._verification, 'changed', side_effect=OSError('file vanished')):
            core._save_task_checkpoint('paused', snapshot=True)
        self.assertTrue(core._checkpoint_store.load()['verification']['overflow'])

    def test_measured_tests_resolve_redundant_failed_edit_on_covered_source(self):
        (self.root/'logic.py').write_text('VALUE=2\n', encoding='utf-8')
        (self.root/'test_logic.py').write_text('import unittest\nfrom logic import VALUE\nclass T(unittest.TestCase):\n def test_value(self): self.assertEqual(VALUE,2)\n', encoding='utf-8')
        core = self.core(); core._begin_task_turn('Fix and test logic')
        args = {'action': 'edit', 'path': str(self.root/'logic.py'), 'find': 'VALUE=1', 'replacement': 'VALUE=2'}
        core._run_recorded_tool('file_ops', args, lambda: core._executar_uma_chamada('file_ops', args))
        self.assertTrue(core._failed_mutations)
        args = {'project': str(self.root), 'start_dir': '.'}
        result = core._run_recorded_tool('run_tests', args, lambda: core._executar_uma_chamada('run_tests', args))
        self.assertTrue(tool_result.normalize(result)['ok'], result)
        self.assertEqual(core._failed_mutations, {})

    def test_declared_command_output_outside_project_keeps_verification_obligation(self):
        active = self.root/'active'; active.mkdir()
        output = self.root/'outside.txt'
        core = self.core(); core._project_folder = str(active)
        core._begin_task_turn('Produce the declared output')
        args = {'language': 'python', 'code': f'from pathlib import Path; Path({str(output)!r}).write_text("actual")',
                'cwd': str(active), 'resources': {'write': [str(output)]}}
        result = core._run_recorded_tool('execute_code', args, lambda: core._executar_uma_chamada('execute_code', args))
        self.assertTrue(tool_result.normalize(result)['ok'], result)
        self.assertIn(str(output), core._verification.completion_error())

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
