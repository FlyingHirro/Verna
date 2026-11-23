"""Regression checks for core permissions, recovery and context accounting."""
import copy
import unittest
from unittest.mock import patch

from App.verna_core import VernaCore
from tools import tool_result
from tools.llamacpp_backend.openai_stream import StreamProtocolError


class CoreQualityTests(unittest.TestCase):
    def core(self):
        return VernaCore(None, persistir=False)

    def test_page_fetch_accepts_unseen_url_without_search(self):
        for name in ('fetch_page', 'fetch_page_js'):
            with self.subTest(tool=name):
                core = self.core()
                args = {'url': 'https://example.com/direct-page'}
                self.assertFalse(core._url_e_conhecida(args['url']))
                with patch('App.verna_core.dispatch', return_value='Page content') as dispatch:
                    result = core._executar_uma_chamada(name, args)
                self.assertEqual(tool_result.normalize(result)['status'], 'ok')
                self.assertEqual(tool_result.text(result), 'Page content')
                dispatch.assert_called_once_with(name, args)

    def test_download_still_requires_observed_url(self):
        core = self.core()
        with patch('App.verna_core.dispatch') as dispatch:
            result = core._executar_uma_chamada(
                'download_file', {'url': 'https://example.com/unseen.zip'})
        self.assertIn('was not found among', tool_result.text(result))
        dispatch.assert_not_called()

    def test_manual_call_cannot_expand_restricted_agent_tools(self):
        core = self.core()
        core._restrito = True
        core._nomes_de_tools = {'calculate'}
        before = core._nomes_de_tools.copy()
        result = core._extrair_tool_call_manual(
            '{"name":"write_file","arguments":{"path":"result.txt","conteudo":"x"}}')
        self.assertIsNone(result)
        self.assertEqual(core._nomes_de_tools, before)
        self.assertEqual(core._extrair_tool_call_manual(
            '{"name":"calculate","arguments":{"expression":"1+1"}}'),
            ('calculate', {'expression': '1+1'}))

    def test_manual_call_respects_integration_allowlist(self):
        core = VernaCore(None, persistir=False, tool_allowlist={'calculate'})
        self.assertIsNone(core._extrair_tool_call_manual(
            '{"name":"write_file","arguments":{}}'))

    def test_manual_call_rejects_non_object_arguments(self):
        core = self.core()
        for arguments in ('[]', '"bad"', 'false', 'null', '0'):
            with self.subTest(arguments=arguments):
                self.assertIsNone(core._extrair_tool_call_manual(
                    '{"name":"calculate","arguments":' + arguments + '}'))

    def test_explicit_empty_parameters_do_not_fall_back_to_other_arguments(self):
        self.assertEqual(self.core()._extrair_tool_call_manual(
            '{"name":"calculate","parameters":{},"arguments":{"expression":"1+1"}}'),
            ('calculate', {}))

    def test_compaction_counts_context_in_tokens_and_keeps_fitting_tool_output(self):
        for context in ('summary', 'actions'):
            with self.subTest(context=context):
                core = self.core()
                core.max_historico_tokens = 2000 if context == 'summary' else 4000
                if context == 'actions':
                    core._action_continuity.extend(
                        {'id': i, 'tool': 'file_ops', 'status': 'ok', 'target': 'a' * 160}
                        for i in range(8))
                current = core._mensagem_tarefa = {'role': 'user', 'content': 'Inspect this result'}
                result = {'role': 'tool', 'tool_name': 'file_ops', 'tool_call_id': 'read-1',
                          'content': tool_result.dumps('x' * 3000)}
                original = copy.deepcopy(result)
                core.historico = [
                    {'role': 'system', 'content': 'Rules'},
                    {'role': 'user', 'content': 'old ' * 3000}, current,
                    {'role': 'assistant', 'content': '', 'tool_calls': [
                        {'id': 'read-1', 'function': {'name': 'file_ops', 'arguments': {}}}]},
                    result,
                ]
                summary = 's' * 1000 if context == 'summary' else ''
                with patch.object(core, '_summarize_context', return_value=summary):
                    core._podar_historico()
                flag = '_context_summary' if context == 'summary' else '_continuity_context'
                self.assertTrue(any(m.get(flag) for m in core.historico))
                self.assertLess(core._tamanho_historico(), core.max_historico_tokens)
                self.assertEqual(result, original)
                self.assertIn(result, core.historico)

    def test_length_after_protocol_recovery_increases_current_budget(self):
        core = self.core()
        payload = {'model': 'fixture', 'messages': [], 'think': False,
                   'tools': [{'type': 'function', 'function': {'name': 'calculate'}}],
                   'options': {'num_predict': 1024}}
        original = copy.deepcopy(payload)
        budgets = []

        def respond(request, timeout):
            budgets.append(request['options']['num_predict'])
            if len(budgets) == 1:
                raise StreamProtocolError('Malformed native call')
            return {'message': {'content': '' if len(budgets) == 2 else 'Recovered'},
                    'done_reason': 'length' if len(budgets) == 2 else 'stop'}

        with patch.object(core, '_consultar_modelo_streaming', side_effect=respond):
            result = core._consultar_com_recuperacao(payload, 5)
        self.assertEqual(budgets, [1024, 4096, 8192])
        self.assertEqual(result['message']['content'], 'Recovered')
        self.assertEqual(payload, original)

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
