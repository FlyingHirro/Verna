import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from App.verna_core import VernaCore
from tools import skills, registry, capabilities, tool_result


class SkillsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.change = patch.object(skills, 'SKILLS_DIR', self.root)
        self.change.start(); self.addCleanup(self.change.stop)
        self.file = self.root / 'example.md'
        self.file.write_text('---\ndescription: Test workflow\n---\n# Instructions\nWORKFLOW_MARKER', encoding='utf-8')

    def test_catalog_has_metadata_only_and_registry_routes_read(self):
        self.assertEqual(skills.catalog()['skills'], [{'name':'example','description':'Test workflow'}])
        self.assertNotIn('WORKFLOW_MARKER', json.dumps(skills.catalog()))
        self.assertIn('WORKFLOW_MARKER', registry.dispatch('skills', {'action':'read','name':'example'}))
        self.assertFalse(registry.requer_confirmacao('skills', {'action':'read'}))
        self.assertEqual(capabilities.required('skills', {}), frozenset({'read'}))

    def test_directory_format_reload_bom_and_invalid_files(self):
        folder = self.root/'folder'; folder.mkdir()
        (folder/'SKILL.md').write_text('# Folder instructions', encoding='utf-8-sig')
        self.assertEqual(skills.read('folder')['directory'], str(folder))
        self.file.write_text('UPDATED_WORKFLOW', encoding='utf-8')
        self.assertEqual(skills.read('example')['content'], 'UPDATED_WORKFLOW')
        for content in ('', 'x'*6001, '---\nmissing delimiter'):
            self.file.write_text(content, encoding='utf-8')
            self.assertTrue(skills.catalog()['errors'])
            with self.assertRaises(ValueError): skills.read('example')

    def test_traversal_and_missing_names_are_rejected(self):
        for name in ('../example', '/example', 'a/b', 'C:\\example', None, '', 'missing'):
            with self.subTest(name=name), self.assertRaises(ValueError): skills.read(name)

    def test_explicit_skill_reaches_payload_and_does_not_leak_to_next_turn(self):
        core = VernaCore(None, persistir=False)
        seen = []
        def respond(payload, timeout):
            seen.append(json.loads(json.dumps(payload['messages'])))
            return {'message': {'role':'assistant','content':'Done'}}
        with patch.object(core, '_consultar_com_recuperacao', side_effect=respond):
            core.enviar_mensagem('/skill example explain this')
            core.enviar_mensagem('Unrelated request')
        self.assertIn('WORKFLOW_MARKER', json.dumps(seen[0]))
        self.assertNotIn('WORKFLOW_MARKER', json.dumps(seen[1]))
        self.assertTrue(any(m.get('content') == '/skill example explain this' for m in seen[0]))

    def test_commands_list_and_missing_skill_do_not_infer_or_dispatch(self):
        core = VernaCore(None, persistir=False)
        with patch.object(core, '_consultar_com_recuperacao') as request:
            self.assertIn('/skill example', core.enviar_mensagem('/skills'))
            self.assertIn('not found', core.enviar_mensagem('/skill missing do this'))
            self.assertIn('/skill nome', core.enviar_mensagem('/skill'))
        request.assert_not_called()

    def test_model_read_activates_once_and_context_budget_is_enforced(self):
        core = VernaCore(None, persistir=False)
        core._preparar_toolkit('Use a workflow')
        core._executar_uma_chamada('skills', {'action':'read','name':'example'})
        core._executar_uma_chamada('skills', {'action':'read','name':'example'})
        self.assertEqual(sum('WORKFLOW_MARKER' in m.get('content','') for m in core.historico), 1)
        for i in range(4):
            (self.root/f'large{i}.md').write_text('x'*5900, encoding='utf-8')
        core._activate_skill('large0')
        core._activate_skill('large1')
        with self.assertRaises(ValueError): core._activate_skill('large2')

    def test_catalog_reaches_model_without_loading_instruction_bodies(self):
        core = VernaCore(None, persistir=False)
        core._preparar_toolkit('Find a relevant workflow')
        context = json.dumps(core.historico)
        self.assertIn('Test workflow', context)
        self.assertNotIn('WORKFLOW_MARKER', context)
        self.assertEqual(core._active_skills, {})

    def test_model_loaded_body_is_removed_next_turn_without_orphaning_tool_calls(self):
        core = VernaCore(None, persistir=False)
        core._preparar_toolkit('Read a skill')
        core.historico.append({'role':'assistant','content':'','tool_calls':[
            {'id':'skill-call','function':{'name':'skills','arguments':{'action':'read','name':'example'}}}]})
        result = core._executar_uma_chamada('skills', {'action':'read','name':'example'})
        self.assertTrue(tool_result.normalize(result)['ok'])
        core.historico.append({'role':'tool','tool_name':'skills','tool_call_id':'skill-call','content':result})
        self.assertIn('WORKFLOW_MARKER', json.dumps(core.historico))
        core._preparar_toolkit('Unrelated next turn')
        self.assertNotIn('WORKFLOW_MARKER', json.dumps(core.historico))
        self.assertEqual(core._active_skills, {})
        self.assertTrue(any(m.get('tool_call_id') == 'skill-call' for m in core.historico))

    def test_three_skill_limit_and_reloading_on_next_turn(self):
        core = VernaCore(None, persistir=False)
        for i in range(4):
            (self.root/f'small{i}.md').write_text(f'Workflow {i}', encoding='utf-8')
        for i in range(3):
            core._activate_skill(f'small{i}')
        with self.assertRaises(ValueError): core._activate_skill('small3')
        self.assertEqual(len(core._active_skills), 3)
        core._preparar_toolkit('/skill example first request')
        self.file.write_text('UPDATED_WORKFLOW', encoding='utf-8')
        core._preparar_toolkit('/skill example second request')
        self.assertIn('UPDATED_WORKFLOW', json.dumps(core.historico))
        self.assertNotIn('WORKFLOW_MARKER', json.dumps(core.historico))

    def test_restricted_agent_cannot_activate_unavailable_tool(self):
        core = VernaCore(None, persistir=False)
        core._restrito = True
        core._nomes_de_tools = {'file_ops'}
        result = core._executar_uma_chamada('skills', {'action':'read','name':'example'})
        self.assertEqual(tool_result.normalize(result)['status'], 'blocked')
        self.assertEqual(core._active_skills, {})

    def test_commands_preserve_history_in_both_modes_without_retrieval_or_inference(self):
        for method in ('enviar_mensagem','enviar_mensagem_autonoma'):
            with self.subTest(method=method):
                core = VernaCore(123, persistir=True)
                with patch('tools.memory.search') as retrieval, patch.object(core, '_consultar_com_recuperacao') as model, \
                     patch('App.verna_core.conversation_store.adicionar_mensagem') as save:
                    answer = getattr(core, method)('/skills')
                self.assertIn('/skill example', answer)
                retrieval.assert_not_called()
                model.assert_not_called()
                self.assertEqual([c.args[1:3] for c in save.call_args_list], [('user','/skills'),('assistant',answer)])

    def test_active_workflow_survives_context_pruning(self):
        core = VernaCore(None, persistir=False)
        core._preparar_toolkit('/skill example perform the task')
        core.max_historico_chars = core._tamanho_historico() + 100
        core.historico.append({'role':'user','content':'old data '*2000})
        core._mensagem_tarefa = {'role':'user','content':'current request'}
        core.historico.append(core._mensagem_tarefa)
        core._podar_historico()
        self.assertIn('WORKFLOW_MARKER', json.dumps(core.historico))
        self.assertLessEqual(core._tamanho_historico(), core.max_historico_chars)

    def test_autonomous_mode_receives_explicit_workflow(self):
        core = VernaCore(None, persistir=False)
        result = {'message': {'role':'assistant','content':'','tool_calls':[{
            'function': {'name':'concluir_tarefa_autonoma','arguments':{'resumo':'Done','status':'completed'}}}]}}
        with patch.object(core, '_consultar_com_recuperacao', return_value=result) as request:
            core.enviar_mensagem_autonoma('/skill example do this')
        self.assertIn('WORKFLOW_MARKER', json.dumps(request.call_args.args[0]['messages']))


if __name__ == '__main__': unittest.main()
