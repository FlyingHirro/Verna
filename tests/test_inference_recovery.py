"""Regression tests for thinking-only native responses and JSON parser loss."""
import copy
import json
import unittest
from unittest.mock import patch

import httpx
from App.verna_core import VernaCore, _pedido_cria_tool, NUM_PREDICT_CREATE_TOOL
from tools import ollama_support, tool_protocol, execution_control as execution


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
        self.assertFalse(seen[1][0]['think'])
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

    def test_known_parser_error_uses_changed_native_settings(self):
        with patch.object(self.core, '_consultar_modelo_streaming', side_effect=[
                ollama_support.ResponseError('prediction aborted, token repeat limit reached', 500), CALL]) as request:
            self.assertEqual(self.core._consultar_com_recuperacao(self.payload, 10), CALL)
        self.assertEqual(request.call_count, 2)
        self.assertFalse(self.core._json_tool_mode)

    def test_unrelated_http_error_is_not_retried(self):
        with patch.object(self.core, '_consultar_modelo_streaming', side_effect=
                          ollama_support.ResponseError('model not found', 404)) as request:
            with self.assertRaises(ollama_support.ResponseError):
                self.core._consultar_com_recuperacao(self.payload, 10)
        self.assertEqual(request.call_count, 1)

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

    @patch('tools.model_config.BACKEND','ollama')
    def test_update_requests_use_code_generation_settings(self):
        for prompt in ('Update your Spotify tool, so that you can access my private playlists. If needed, search for the documentation',
                       'Fix the Spotify tool', 'Atualize a ferramenta Spotify', 'corrigir ferramenta',
                       'The tool needs an update'):
            self.assertTrue(_pedido_cria_tool(prompt), prompt)
        self.assertFalse(_pedido_cria_tool('Play a song on Spotify'))
        for method in ('enviar_mensagem', 'enviar_mensagem_autonoma'):
            for level, expected in (('ligado', True), ('desligado', False), ('baixo', 'low')):
                with self.subTest(method=method, level=level):
                    core = VernaCore(None, persistir=False, nivel_thinking=level)
                    with patch.object(core, '_preparar_toolkit'), \
                         patch.object(core, '_consultar_com_recuperacao', side_effect=execution.OperationStopped('timeout')) as request:
                        getattr(core, method)('Update your Spotify tool')
                    wire = request.call_args.args[0]
                    self.assertEqual(wire['think'], expected)
                    self.assertEqual(wire['options']['draft_num_predict'], 0)
                    self.assertEqual(wire['options']['num_predict'], NUM_PREDICT_CREATE_TOOL)

    def test_thinking_is_forwarded_to_ui_separately_from_answer(self):
        from ollama import ChatResponse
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

    @patch.object(ollama_support, 'BACKEND', 'ollama')
    def test_gemma_json_stream_enables_channel_parser(self):
        requests, records = [], []
        self.core._json_tool_mode = True
        def handler(request):
            requests.append(json.loads(request.content))
            body = {'model': 'local', 'message': {'role': 'assistant', 'content': json.dumps({
                'response': '', 'tool_calls': [{'name': 'read_file', 'arguments': {'path': 'spotify.py'}}]})},
                    'done': True, 'done_reason': 'stop'}
            return httpx.Response(200, text=json.dumps(body))
        factory = lambda **kwargs: ollama_support.ollama_client(transport=httpx.MockTransport(handler), **kwargs)
        self.payload['think'] = False
        with patch('App.verna_core.json_transport_needs_thinking', return_value=True), \
             patch('App.verna_core.ollama_client', side_effect=factory), \
             patch.object(ollama_support.ollama_telemetry, 'record', side_effect=records.append):
            body = self.core._consultar_modelo_streaming(self.payload, 10)
        self.assertTrue(requests[0]['think'])
        self.assertEqual(body['message']['tool_calls'][0]['function']['arguments'], {'path': 'spotify.py'})
        self.assertTrue(records[0]['think'])

    def test_family_detection_uses_metadata_not_alias_name(self):
        ollama_support.json_transport_needs_thinking.cache_clear()
        self.addCleanup(ollama_support.json_transport_needs_thinking.cache_clear)
        with patch.object(ollama_support, 'ollama_client') as factory:
            info = factory.return_value.__enter__.return_value.show.return_value
            info.model_dump.return_value = {'details': {'family': 'gemma4'}, 'capabilities': ['thinking']}
            self.assertTrue(ollama_support.json_transport_needs_thinking('custom-alias'))
            self.assertTrue(ollama_support.json_transport_needs_thinking('custom-alias'))
            factory.return_value.__enter__.return_value.show.assert_called_once()
            info.model_dump.return_value = {'details': {'family': 'llama'}, 'capabilities': []}
            self.assertFalse(ollama_support.json_transport_needs_thinking('another-alias'))

    @patch.object(ollama_support, 'BACKEND', 'ollama')
    def test_thinking_only_is_empty_in_telemetry_without_saving_thoughts(self):
        records = []
        def handler(request):
            return httpx.Response(200, text=json.dumps({'model': 'test', 'message': {
                'role': 'assistant', 'thinking': 'PRIVATE', 'content': ''}, 'done': True, 'done_reason': 'stop'}))
        with patch.object(ollama_support.ollama_telemetry, 'record', side_effect=records.append):
            with ollama_support.ollama_client(transport=httpx.MockTransport(handler)) as client:
                list(client.chat(model='test', messages=[], stream=True))
        self.assertEqual(records[0]['status'], 'empty')
        self.assertEqual(records[0]['thinking_chars'], 7)
        self.assertNotIn('PRIVATE', json.dumps(records))


if __name__ == '__main__':
    unittest.main()
