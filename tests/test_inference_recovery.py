"""Regression tests for thinking-only native responses and JSON parser loss."""
import contextlib
import copy
import json
import unittest
from unittest.mock import Mock, patch

import httpx
from App.verna_core import VernaCore, _pedido_cria_tool, NUM_PREDICT_CREATE_TOOL
from tools import inference_support, tool_protocol, execution_control as execution


TOOLS = [{'type': 'function', 'function': {'name': 'read_file', 'parameters': {
    'type': 'object', 'properties': {'path': {'type': 'string'}}, 'required': ['path']}}}]
EMPTY = {'message': {'role': 'assistant', 'content': ''}, 'done_reason': 'stop',
         'thinking_chars': 3992, 'eval_count': 875}
CALL = {'message': {'role': 'assistant', 'content': '', 'tool_calls': [
    {'function': {'name': 'read_file', 'arguments': {'path': 'spotify.py'}}}]}, 'done_reason': 'stop'}


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.core = VernaCore(None, persistir=False)
        self.payload = {'model': 'local', 'messages': [{'role': 'user', 'content': 'Update Spotify tool'}],
                        'tools': TOOLS, 'think': True,
                        'options': {'temperature': .7, 'num_predict': 500, 'draft_num_predict': 2}}

    def test_empty_thinking_retries_native_before_json_and_remembers_working_mode(self):
        seen = []
        original = copy.deepcopy(self.payload)
        def respond(payload, timeout):
            seen.append((copy.deepcopy(payload), self.core._json_tool_mode))
            return EMPTY if len(seen) == 1 else CALL
        with patch.object(self.core, '_consultar_modelo_streaming', side_effect=respond):
            self.assertEqual(self.core._consultar_com_recuperacao(self.payload, 10), CALL)
            self.core._consultar_com_recuperacao(self.payload, 10)
        self.assertEqual(self.payload, original)
        self.assertEqual([mode for _, mode in seen], [False, False, False])
        self.assertTrue(seen[0][0]['think'])
        self.assertTrue(seen[1][0]['think'])
        self.assertTrue(seen[2][0]['think'])
        for payload, _ in seen[1:]:
            self.assertEqual(payload['options']['draft_num_predict'], 0)
            self.assertEqual(payload['messages'], original['messages'])

    def test_native_failures_escalate_once_and_never_execute_tools(self):
        modes = []
        def respond(payload, timeout):
            modes.append(self.core._json_tool_mode)
            return CALL if self.core._json_tool_mode else EMPTY
        with patch.object(self.core, '_consultar_modelo_streaming', side_effect=respond), \
             patch('App.verna_core.dispatch') as dispatch:
            self.assertEqual(self.core._consultar_com_recuperacao(self.payload, 10), CALL)
        self.assertEqual(modes, [False, False, True])
        dispatch.assert_not_called()

    def test_no_replay_after_valid_call_and_no_unbounded_retries(self):
        with patch.object(self.core, '_consultar_modelo_streaming', return_value=CALL) as request:
            self.core._consultar_com_recuperacao(self.payload, 10)
        self.assertEqual(request.call_count, 1)
        with patch.object(self.core, '_consultar_modelo_streaming', return_value=EMPTY) as request:
            self.core._consultar_com_recuperacao(self.payload, 10)
        self.assertEqual(request.call_count, 3)

    def test_cancel_does_not_retry(self):
        def respond(*args, **kwargs):
            self.core.cancelar_modo_autonomo()
            return EMPTY
        with patch.object(self.core, '_consultar_modelo_streaming', side_effect=respond) as request:
            self.core._consultar_com_recuperacao(self.payload, 10)
        self.assertEqual(request.call_count, 1)

    def test_recovery_preserves_large_code_budget(self):
        self.payload['options']['num_predict'] = NUM_PREDICT_CREATE_TOOL
        budgets = []
        def respond(payload, timeout):
            budgets.append(payload['options']['num_predict'])
            return EMPTY
        with patch.object(self.core, '_consultar_modelo_streaming', side_effect=respond):
            self.core._consultar_com_recuperacao(self.payload, 10)
        self.assertTrue(all(b >= NUM_PREDICT_CREATE_TOOL for b in budgets))

    def test_length_increases_budget_and_invalid_json_is_not_replayed(self):
        self.core._json_tool_mode = True
        seen = []
        def respond(payload, timeout):
            seen.append(payload['options']['num_predict'])
            return {**EMPTY, 'done_reason': 'length' if len(seen) == 1 else 'stop',
                    'tool_protocol_error': 'invalid JSON'}
        with patch.object(self.core, '_consultar_modelo_streaming', side_effect=respond):
            self.core._consultar_com_recuperacao(self.payload, 10)
        self.assertEqual(seen, [4096, 8192])

    def test_update_requests_use_code_generation_settings(self):
        for prompt in ('Update your Spotify tool, so that you can access my private playlists. If needed, search for the documentation',
                       'Fix the Spotify tool', 'Atualize a ferramenta Spotify', 'corrigir ferramenta',
                       'The tool needs an update'):
            self.assertTrue(_pedido_cria_tool(prompt), prompt)
        self.assertFalse(_pedido_cria_tool('Play a song on Spotify'))
        metadata = {'thinking_values': [False, 'low', 'medium', 'high'], 'thinking_default': True, 'context': 8192}
        for method in ('enviar_mensagem', 'enviar_mensagem_autonoma'):
            for level, expected in (('ligado', True), ('desligado', False), ('baixo', 'low')):
                with self.subTest(method=method, level=level):
                    core = VernaCore(None, persistir=False, nivel_thinking=level)
                    with patch('tools.inference_backend.metadata', return_value=metadata), \
                         patch.object(core, '_preparar_toolkit'), \
                         patch.object(core, '_consultar_com_recuperacao', side_effect=execution.OperationStopped('timeout')) as request:
                        getattr(core, method)('Update your Spotify tool')
                    wire = request.call_args.args[0]
                    self.assertEqual(wire['think'], expected)
                    self.assertEqual(wire['options']['draft_num_predict'], 0)
                    self.assertEqual(wire['options']['num_predict'], NUM_PREDICT_CREATE_TOOL)

    def test_thinking_is_forwarded_to_ui_separately_from_answer(self):
        from tools.llamacpp_backend.provider_client import ResponseView as ChatResponse
        thoughts, text = [], []
        core = VernaCore(None, persistir=False, on_pensamento=thoughts.append, on_texto=text.append)
        chunks = [
            ChatResponse(model='local', message={'role': 'assistant', 'thinking': 'Checking '}),
            ChatResponse(model='local', message={'role': 'assistant', 'thinking': 'the tool.'}),
            ChatResponse(model='local', message={'role': 'assistant', 'content': 'Done'},
                         done=True, done_reason='stop')]
        body = core._acumular_stream(iter(chunks), {'role': 'assistant', 'content': ''}, {}, {'thinking_chars': 0})
        self.assertEqual(''.join(thoughts), 'Checking the tool.')
        self.assertEqual(body['thinking_chars'], len('Checking the tool.'))
        self.assertEqual(body['message']['content'], 'Done')
        self.assertEqual(''.join(e['text'] for e in text if e['kind'] == 'delta'), 'Done')

    def test_json_keeps_thinking_setting_and_validates_all_calls_before_dispatch(self):
        wire = tool_protocol.json_tool_payload(self.payload)
        self.assertTrue(wire['think'])
        self.assertNotIn('tools', wire)
        data = {'response': '', 'tool_calls': [
            {'name': 'read_file', 'arguments': {'path': 'spotify.py'}},
            {'name': 'read_file', 'arguments': {}}]}
        with self.assertRaises(ValueError):
            tool_protocol.decode_json_tool_response({'message': {'content': json.dumps(data)}}, TOOLS)

    def test_json_recovery_preserves_disabled_thinking(self):
        from tools.llamacpp_backend.provider_client import ResponseView
        core=VernaCore(None,persistir=False)
        core._json_tool_mode=True
        with patch('App.verna_core.inference_client') as factory:
            client=factory.return_value.__enter__.return_value
            client.chat.return_value=(chunk for chunk in [ResponseView({'done':True,'done_reason':'stop',
                'message':{'role':'assistant','content':'{"response":"Done","tool_calls":[]}'}})])
            result=core._consultar_modelo_streaming({'model':'fixture','messages':[],
                'tools':TOOLS,'think':False},timeout=5)
        self.assertFalse(client.chat.call_args.kwargs['think'])
        self.assertEqual(result['message']['content'],'Done')

    def test_thinking_only_is_empty_in_telemetry_without_saving_thoughts(self):
        records = []
        events = [
            {'choices': [{'delta': {'reasoning_content': 'PRIVATE'}}]},
            {'choices': [{'delta': {}, 'finish_reason': 'stop'}],
             'usage': {'prompt_tokens': 1, 'completion_tokens': 0}}]
        def handler(request):
            return httpx.Response(200, text=''.join('data: ' + json.dumps(e) + '\n\n' for e in events) + 'data: [DONE]\n\n')
        from tools.llamacpp_backend.managed_client import ManagedClient
        descriptor = {'url': 'http://127.0.0.1:9', 'context': 4096, 'draft_tokens': 0,
                      'aliases': ['test'], 'server_alias': 'test', 'thinking_default': True}
        supervisor = Mock()
        supervisor.lease.side_effect = lambda *args: contextlib.nullcontext(descriptor)
        def create_client(timeout, client_kwargs):
            return ManagedClient(supervisor, {'default_context': 4096, 'default_draft': 0}, timeout, client_kwargs)
        with patch.object(inference_support.inference_telemetry, 'record', side_effect=records.append), \
             patch('tools.llamacpp_backend.factory.create_client', side_effect=create_client):
            with inference_support.inference_client(transport=httpx.MockTransport(handler)) as client:
                list(client.chat(model='test', messages=[], stream=True))
        self.assertEqual(records[0]['status'], 'empty')
        self.assertEqual(records[0]['thinking_chars'], 7)
        self.assertNotIn('PRIVATE', json.dumps(records))

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
