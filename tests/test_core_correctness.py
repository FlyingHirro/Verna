"""Delivery checks, text-written tool calls and sub-agent protocol stay correct."""
import json
import unittest
from unittest.mock import patch

from App.verna_core import VernaCore


class DeliveryPathTests(unittest.TestCase):
    def test_framework_names_and_domains_are_not_requested_files(self):
        paths = VernaCore._delivery_paths
        self.assertEqual(paths('a Node.js script using Vue.js for example.com, e.g. a demo'), [])
        self.assertEqual(paths('save report.md and app.js'), ['report.md', 'app.js'])
        self.assertEqual(paths('write `Node.js` exactly'), ['Node.js'])  # Quoted stays explicit.
        self.assertEqual(paths(r'create C:\work\site.com'), [r'C:\work\site.com'])

    def test_creating_a_node_script_is_not_a_missing_file(self):
        core = VernaCore(None, persistir=False)
        core._task_state = {'original_request': 'Create a Node.js script that prints hello'}
        requested, targets, _ = core._delivery_requirements()
        self.assertNotIn('Node.js', targets)

    def test_research_path_comes_only_from_the_current_request(self):
        core = VernaCore(None, persistir=False)
        core.historico.append({'role': 'user', 'content': r'leia C:\docs\contrato.pdf'})
        core._mensagem_tarefa = {'role': 'user', 'content': 'pesquise X'}
        core.historico.append(core._mensagem_tarefa)
        self.assertIsNone(core._caminho_do_pedido())
        core._mensagem_tarefa['content'] = r'pesquise X e salve em C:\docs\relatorio.md'
        self.assertEqual(core._caminho_do_pedido(), r'C:\docs\relatorio.md')

    def test_requested_summary_is_not_swapped_for_the_full_report(self):
        core = VernaCore(None, persistir=False)
        words = ' '.join(f'palavra{i:03d}' for i in range(200))
        core._relatorio_pendente = words
        short = ' '.join(words.split()[:40])
        core._mensagem_tarefa = {'role': 'user', 'content': 'grave um resumo curto do relatório'}
        self.assertFalse(core._parece_relatorio(short))
        core._mensagem_tarefa = {'role': 'user', 'content': 'grave o relatório no arquivo'}
        self.assertTrue(core._parece_relatorio(short))


class ManualCallTests(unittest.TestCase):
    def test_json_shown_in_an_answer_is_not_executed(self):
        core = VernaCore(None, persistir=False)
        answer = ('Here is your package.json:\n```json\n'
                  + json.dumps({'name': 'calculate', 'version': '1.0.0', 'scripts': {'start': 'node .'}})
                  + '\n```\nRun npm install afterwards and then npm start to launch the app locally.')
        self.assertIsNone(core._extrair_tool_call_manual(answer))
        prose = 'Example: {"name": "calculate", "arguments": {"expression": "1+1"}} ' + 'explanation ' * 30
        self.assertIsNone(core._extrair_tool_call_manual(prose))

    def test_a_reply_that_is_a_call_still_runs(self):
        core = VernaCore(None, persistir=False)
        call = '{"name": "calculate", "arguments": {"expression": "2*3"}}'
        self.assertEqual(core._extrair_tool_call_manual(call), ('calculate', {'expression': '2*3'}))
        self.assertEqual(core._extrair_tool_call_manual('Calculando:\n```json\n' + call + '\n```'),
                         ('calculate', {'expression': '2*3'}))

    def test_broken_call_nudge_is_sent_once_then_the_answer_is_delivered(self):
        core = VernaCore(None, persistir=False)
        explanation = 'The schema is "name": "search", "parameters": {"q": "text"} as shown.'
        replies = [{'message': {'role': 'assistant', 'content': explanation}}] * 3
        with patch.object(core, '_preparar_toolkit'), \
             patch.object(core, '_consultar_com_recuperacao', side_effect=replies) as request:
            self.assertEqual(core.enviar_mensagem('explain the schema'), explanation)
        self.assertEqual(request.call_count, 2)


class SubAgentProtocolTests(unittest.TestCase):
    def test_invalid_arguments_get_the_identity_of_their_call(self):
        from App.subagentes import SubAgente
        agent = SubAgente(tipo='leitura')
        agent.historico.append({'role': 'assistant', 'content': '', 'tool_calls': [
            {'id': 'good', 'type': 'function', 'function': {'name': 'calculate', 'arguments': {'expression': '1+1'}}},
            {'id': 'bad', 'type': 'function', 'function': {'name': 'calculate', 'arguments': 'not json'}}]})
        with patch.object(VernaCore, '_executar_uma_chamada', return_value='{"ok": true}'):
            agent._executar_chamadas([('calculate', {'expression': '1+1'}), ('calculate', 'not json')])
        results = {m.get('tool_call_id'): m['content'] for m in agent.historico if m.get('role') == 'tool'}
        self.assertEqual(set(results), {'good', 'bad'})
        self.assertIn('invalid JSON', results['bad'])

    def test_sub_agent_compaction_never_calls_the_model(self):
        from App.subagentes import SubAgente
        agent = SubAgente(tipo='leitura')
        with patch('App.verna_core.inference_client', side_effect=AssertionError('model called')):
            summary = agent._summarize_context([{'role': 'user', 'content': 'old page text ' * 50}])
        self.assertIsInstance(summary, str)


from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
