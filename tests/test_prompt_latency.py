"""Prompt reuse preserves instruction authority, request order and tool evidence."""
import copy
from contextlib import contextmanager
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from App.harness import merge_system_messages
from App.prompt_context import messages_for_request, TURN_DATA
from App.verna_core import VernaCore
from tools import skills, tool_catalog, tool_result, registry, execution_control
from tools.llamacpp_backend.provider_client import LlamaCppClient, ResponseView
from tools.llamacpp_backend.openai_stream import verna_chunks, timing_metadata
from tools.inference_support import MeasuredClient


class PromptLatencyTests(unittest.TestCase):
    def history(self, revision):
        current = {'role': 'user', 'content': 'Continue the original work.'}
        data = {'role': 'user', '_task_checkpoint': True,
                'content': f'Checkpoint revision {revision}; preserve constraints.'}
        history = [{'role': 'system', 'content': 'Authoritative instructions'}, data,
                   {'role': 'user', 'content': 'Old user request'},
                   {'role': 'assistant', 'content': 'Old answer'}, current,
                   {'role': 'assistant', 'tool_calls': [{'id': 'read', 'function': {
                       'name': 'file_ops', 'arguments': {'action': 'read', 'path': 'x'}}}]},
                   {'role': 'tool', 'tool_name': 'file_ops', 'tool_call_id': 'read',
                    'content': tool_result.dumps('Observed bytes')}]
        return history, current, data

    def test_mutable_progress_moves_after_history_before_request_without_changing_roles(self):
        original, current, data = self.history(1)
        before = copy.deepcopy(original)
        prepared = messages_for_request(original, current)
        self.assertEqual(original, before)
        self.assertEqual(prepared, [original[0], original[2], original[3], data, current, *original[5:]])
        self.assertEqual(prepared[0]['content'], 'Authoritative instructions')
        self.assertEqual(prepared[-2:], original[-2:])

    def test_changed_checkpoint_preserves_full_old_conversation_prefix(self):
        first, first_request, _ = self.history(1)
        second, second_request, _ = self.history(2)
        a = messages_for_request(first, first_request)
        b = messages_for_request(second, second_request)
        self.assertEqual(a[:3], b[:3])
        self.assertNotEqual(a[3], b[3])
        self.assertEqual({m['role'] for m in a}, {m['role'] for m in first})

    def test_data_tags_never_demote_system_instructions_or_reorder_unknown_requests(self):
        original, current, _ = self.history(1)
        trusted = {'role': 'system', '_task_checkpoint': True, 'content': 'Keep this authoritative.'}
        original.insert(1, trusted)
        prepared = merge_system_messages(messages_for_request(original, current))
        self.assertIn('Keep this authoritative.', prepared[0]['content'])
        self.assertNotIn('Checkpoint revision', prepared[0]['content'])
        self.assertEqual(messages_for_request(original), original)

    def test_all_transient_facts_survive_and_latest_request_stays_after_them(self):
        facts = [{'role': 'user', flag: True, 'content': flag} for flag in sorted(TURN_DATA)]
        request = {'role': 'user', 'content': 'Current actual request'}
        old = {'role': 'assistant', 'content': 'Earlier answer'}
        result = messages_for_request([*facts, old, request], request)
        self.assertEqual(result, [old, *facts, request])

    def test_only_consumed_discovery_metadata_is_compacted_and_audit_copy_is_unchanged(self):
        options = {'available_tools': [{'name': 'fixture', 'description': 'Long description ' * 100, 'loaded': False}]}
        for content in (tool_result.dumps(options), tool_result.normalize(options)):
            with self.subTest(content_type=type(content).__name__):
                entry = {'role': 'tool', 'tool_name': 'load_tools', 'tool_call_id': 'catalog', 'content': content}
                original = copy.deepcopy(entry)
                self.assertEqual(messages_for_request([entry]), [original])
                prepared = messages_for_request([entry, {'role': 'assistant', 'content': 'I selected fixture'}])
                self.assertEqual(entry, original)
                data = tool_result.payload(prepared[0]['content'])
                self.assertEqual(data['available_tools'], [{'name': 'fixture', 'loaded': False}])
                self.assertEqual(prepared[0]['tool_call_id'], 'catalog')
                self.assertLess(len(json.dumps(prepared[0])), len(json.dumps(entry)) // 2)

    def test_failed_catalogs_and_external_results_retain_their_evidence(self):
        for name, content in [('load_tools', tool_result.dumps('Error: query unavailable')),
                              ('file_ops', tool_result.dumps({'available_tools': ['file contents']}))]:
            history = [{'role': 'tool', 'tool_name': name, 'content': content}, {'role': 'assistant', 'content': 'Next'}]
            self.assertEqual(messages_for_request(history), history)

    def test_discovery_descriptions_are_bounded_and_loaded_schema_is_complete(self):
        schema = {'type': 'function', 'function': {'name': 'fixture', 'description': 'Capability description ' * 100,
                  'parameters': {'type': 'object', 'properties': {'value': {'type': 'string'}}}}}
        options = tool_catalog.options([schema])
        self.assertLessEqual(len(options['available_tools'][0]['description']), 180)
        self.assertEqual(tool_catalog.schemas_for_request([schema], {'fixture'}), [schema])

    def test_skill_body_travels_in_tool_result_not_system_prompt(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(skills, 'SKILLS_DIR', Path(folder)):
            (Path(folder) / 'fixture.md').write_text('---\ndescription: Test workflow metadata\n---\nUNIQUE_SKILL_INSTRUCTION', encoding='utf-8')
            core = VernaCore(None, persistir=False)
            core._preparar_toolkit('Read a workflow')
            system = merge_system_messages(core.historico)[0]['content']
            value = tool_result.payload(core._executar_uma_chamada('skills', {'action': 'read', 'name': 'fixture'}))
            self.assertTrue(value['activated'])
            self.assertEqual(value['content'].count('UNIQUE_SKILL_INSTRUCTION'), 1)
            self.assertNotIn('UNIQUE_SKILL_INSTRUCTION', json.dumps(core.historico))
            self.assertEqual(merge_system_messages(core.historico)[0]['content'], system)
            self.assertEqual(len(core._active_skills), 1)

    def test_desktop_task_identity_does_not_change_the_system_prefix(self):
        core = VernaCore(None, persistir=False)
        core.persistir = True
        core.conversation_id = 123
        from tools import workspace_store, conversation_store
        with patch.object(workspace_store, 'project_for', return_value=None), \
             patch.object(workspace_store, 'project_context', return_value=None), \
             patch.object(workspace_store, 'get', return_value=None), \
             patch.object(conversation_store, 'buscar_mensagens', return_value=[]), \
             patch('tools.memory.search', return_value={'memories': []}):
            core._desktop_task_id = 'first-internal-task-id'
            core._preparar_toolkit('First request')
            first = merge_system_messages(core.historico)[0]['content']
            core._desktop_task_id = 'second-internal-task-id'
            core._preparar_toolkit('Second request')
            second = merge_system_messages(core.historico)[0]['content']
        self.assertEqual(first, second)
        self.assertIn('task_progress is available', first)
        self.assertNotIn('first-internal-task-id', first)
        self.assertNotIn('second-internal-task-id', second)

    def test_next_message_keeps_the_whole_previous_prompt_when_the_saved_summary_changes(self):
        """The app saves the last reply into the conversation summary after every turn. Sending
        that new copy right after the system prompt made every message re-read the conversation."""
        from tools import workspace_store, conversation_store
        from tools.llamacpp_backend.openai_stream import messages_to_openai
        core = VernaCore(None, persistir=False)
        core.conversation_id = 123
        saved = {'decisions': ['Use SQLite'], 'last_response': 'Earlier answer', 'message_count': 4}

        def turn(text, answer):
            core.persistir = True          # only the retrieval/summary step; no checkpoint files
            core._preparar_toolkit(text)
            core.persistir = False
            core._begin_task_turn(text)
            core._mensagem_tarefa = {'role': 'user', 'content': text}
            core.historico.append(core._mensagem_tarefa)
            core._podar_historico()
            sent = messages_to_openai(merge_system_messages(
                messages_for_request(core.historico, core._mensagem_tarefa)))
            core.historico.append({'role': 'assistant', 'content': answer})
            return sent

        with patch.object(workspace_store, 'project_for', return_value=None), \
             patch.object(workspace_store, 'project_context', return_value=None), \
             patch.object(workspace_store, 'get', side_effect=lambda kind, _id: dict(saved) if kind == 'summary' else None), \
             patch.object(conversation_store, 'buscar_mensagens', return_value=[]), \
             patch('tools.memory.search', return_value={'memories': []}):
            first = turn('First request', 'First answer')
            self.assertIn('Use SQLite', json.dumps(first), 'a reopened conversation still gets its summary')
            # What workspace_features saves once the reply is delivered.
            saved.update(last_response='First answer', last_request='First request', message_count=6)
            second = turn('Second request', 'Second answer')
        self.assertEqual(second[:len(first)], first)

    def test_measured_client_records_real_cache_counters(self):
        from unittest.mock import Mock
        fake = Mock(config={})
        fake.chat.return_value = (ResponseView({'done': True, 'done_reason': 'stop',
            'message': {'content': 'OK'}, 'prompt_cached_tokens': 7000, 'prompt_processed_tokens': 40}) for _ in range(1))
        records = []
        with patch('tools.inference_telemetry.record', side_effect=records.append):
            result = list(MeasuredClient(fake, execution_control.ExecutionControl(timeout=5)).chat(model='fixture', stream=True))
        self.assertEqual(len(result), 1)
        self.assertEqual(records[0]['prompt_cached_tokens'], 7000)
        self.assertEqual(records[0]['prompt_processed_tokens'], 40)

    def test_actual_stream_prepares_context_without_mutating_the_owning_history(self):
        core = VernaCore(None, persistir=False)
        core.historico, core._mensagem_tarefa, _ = self.history(1)
        original = copy.deepcopy(core.historico)
        sent = []
        @contextmanager
        def stream(_factory, payload, *_args):
            sent.append(payload)
            yield iter([ResponseView({'done': True, 'done_reason': 'stop', 'message': {'content': 'OK'}})])
        with patch.object(core._runtime_harness, 'stream', side_effect=stream):
            core._consultar_modelo_streaming({'model': 'fixture', 'messages': core.historico, 'think': False}, 5)
        self.assertEqual(core.historico, original)
        self.assertEqual(sent[0]['messages'][3]['content'], original[1]['content'])

    def test_cache_timings_survive_sse_usage_events_and_missing_values_stay_unknown(self):
        events = [{'choices': [{'delta': {'thinking': 'ignored', 'content': 'OK'}, 'finish_reason': 'stop'}],
                   'timings': {'cache_n': 7000, 'prompt_n': 40, 'prompt_ms': 123}},
                  {'choices': [], 'usage': {'prompt_tokens': 7040, 'completion_tokens': 1,
                                          'prompt_tokens_details': {'cached_tokens': 7000}}}]
        final = list(verna_chunks(events, 'fixture'))[-1]
        self.assertEqual(final['prompt_cached_tokens'], 7000)
        self.assertEqual(final['prompt_processed_tokens'], 40)
        self.assertEqual(final['prompt_eval_duration'], 123000000)
        self.assertEqual(timing_metadata({}), {})
        self.assertNotIn('prompt_cached_tokens', timing_metadata({'timings': {'cache_n': -1}}))
        self.assertEqual(timing_metadata({'usage': {'prompt_tokens_details': {'cached_tokens': 0}}}), {'prompt_cached_tokens': 0})

    def _tool_turn(self, core, index, size=2400):
        call = {'role': 'assistant', 'content': '', 'tool_calls': [{'id': f'c{index}', 'function': {
            'name': 'file_ops', 'arguments': {'action': 'read', 'path': f'f{index}.txt'}}}]}
        result = {'role': 'tool', 'tool_name': 'file_ops', 'tool_call_id': f'c{index}',
                  'content': tool_result.dumps(f'bytes {index} ' + 'x' * size)}
        core.historico.extend([call, result])
        core._action_continuity.append({'id': index, 'tool': 'file_ops', 'status': 'ok'})

    def _full_core(self, limit):
        core = VernaCore(None, persistir=False)
        core.historico = [{'role': 'system', 'content': 'Stable system prompt.'}]
        core._mensagem_tarefa = {'role': 'user', 'content': 'Read every file.'}
        core.historico.append(core._mensagem_tarefa)
        index = 0
        while core._tamanho_historico() < limit:
            self._tool_turn(core, index); index += 1
        return core, index

    def test_pruning_leaves_headroom_so_following_turns_reuse_the_prompt_prefix(self):
        """A full context must not be re-trimmed (and re-prefilled) on every tool turn."""
        limit = 20000
        core, index = self._full_core(limit)
        summaries = []
        with patch.object(core, '_summarize_context', side_effect=lambda removed: summaries.append(removed) or 'summary'):
            core._podar_historico(limit)
            self.assertEqual(len(summaries), 1)
            for step in range(3):
                before = copy.deepcopy(merge_system_messages(messages_for_request(core.historico, core._mensagem_tarefa)))
                self._tool_turn(core, index + step)
                core._podar_historico(limit)
                after = merge_system_messages(messages_for_request(core.historico, core._mensagem_tarefa))
                self.assertEqual(after[:len(before)], before, f'prefix changed on turn {step}')
            self.assertEqual(len(summaries), 1, 'summary request repeated on non-pruning turns')

    def test_between_trims_no_tool_result_is_shortened_to_make_room_for_the_handoff(self):
        """The summary and action index re-added after pruning must not be paid for, each turn,
        by shortening an earlier tool result (that rewrites the middle of the prompt every round)."""
        limit = 20000
        core, index = self._full_core(limit)
        core._plan = {'plan': [{'step': 'Read files', 'status': 'in_progress'}], 'explanation': ''}
        summary = 'S' * 5000                      # model summaries run up to ~6000 chars
        trims = []
        with patch.object(core, '_summarize_context', side_effect=lambda removed: trims.append(1) or summary):
            core._podar_historico(limit)
            self.assertEqual(len(trims), 1)
            for step in range(80):
                before = copy.deepcopy(merge_system_messages(messages_for_request(core.historico, core._mensagem_tarefa)))
                trimmed = len(trims)
                self._tool_turn(core, index + step)
                core._podar_historico(limit)
                if len(trims) > trimmed:
                    continue                      # a real trim may re-read; that's the expected moment
                after = merge_system_messages(messages_for_request(core.historico, core._mensagem_tarefa))
                self.assertEqual(after[:len(before)], before, f'prefix rewritten without a trim on step {step}')
                if len(trims) >= 3:
                    break                         # checked the turns after two later trims too
            self.assertGreaterEqual(len(trims), 3, 'expected two more trims within 80 turns')
        self.assertLessEqual(core._tamanho_historico(), limit)

    def test_pruning_still_fits_the_live_budget(self):
        limit = 20000
        core, _ = self._full_core(limit)
        with patch.object(core, '_summarize_context', return_value='summary'):
            core._podar_historico(limit)
        self.assertLessEqual(core._tamanho_historico(), limit)
        self.assertIs(core.historico[1 if not core.historico[1].get('_continuity_context') else 2]['role'], 'user')
        self.assertIn(core._mensagem_tarefa, core.historico)

    def test_native_provider_requests_prompt_reuse_with_full_schema_validation_intact(self):
        descriptor = {'aliases': ['fixture'], 'server_alias': 'fixture', 'context': 8192,
                      'draft_tokens': 0, 'thinking_default': False}
        with LlamaCppClient('http://127.0.0.1', descriptor) as client:
            body = client.build_request('fixture', [{'role': 'user', 'content': 'Hello'}], tools=[tool_catalog.SCHEMA])
        self.assertIs(body['cache_prompt'], True)
        self.assertTrue(body['tools'])
        self.assertTrue(registry.argument_error('load_tools', {'names': []}))

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
