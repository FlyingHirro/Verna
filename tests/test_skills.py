import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from App.verna_core import VernaCore
from tools import skills, registry, capabilities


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
        core._executar_operacao('skills', {'action':'read','name':'example'}, False)
        core._executar_operacao('skills', {'action':'read','name':'example'}, False)
        self.assertEqual(sum('WORKFLOW_MARKER' in m.get('content','') for m in core.historico), 1)
        for i in range(4):
            (self.root/f'large{i}.md').write_text('x'*5900, encoding='utf-8')
        core._activate_skill('large0')
        core._activate_skill('large1')
        with self.assertRaises(ValueError): core._activate_skill('large2')

    def test_autonomous_mode_receives_explicit_workflow(self):
        core = VernaCore(None, persistir=False)
        result = {'message': {'role':'assistant','content':'','tool_calls':[{
            'function': {'name':'concluir_tarefa_autonoma','arguments':{'resumo':'Done','status':'completed'}}}]}}
        with patch.object(core, '_consultar_com_recuperacao', return_value=result) as request:
            core.enviar_mensagem_autonoma('/skill example do this')
        self.assertIn('WORKFLOW_MARKER', json.dumps(request.call_args.args[0]['messages']))


if __name__ == '__main__': unittest.main()
