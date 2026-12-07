import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from App.verna_core import VernaCore
from tools import skills, registry, capabilities, tool_result


import importlib.util

_HAS_WEBVIEW = importlib.util.find_spec('webview') is not None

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
        for content in ('', 'x'*(skills.MAX_SKILL_CHARS+1), '---\nmissing delimiter'):
            self.file.write_text(content, encoding='utf-8')
            self.assertTrue(skills.catalog()['errors'])
            with self.assertRaises(ValueError): skills.read('example')

    def test_traversal_and_missing_names_are_rejected(self):
        for name in ('../example', '/example', 'a/b', 'C:\\example', None, '', 'missing'):
            with self.subTest(name=name), self.assertRaises(ValueError): skills.read(name)

    def test_explicit_skill_stays_active_across_turns_until_turned_off(self):
        core = VernaCore(None, persistir=False)
        seen = []
        def respond(payload, timeout):
            seen.append(json.loads(json.dumps(payload['messages'])))
            return {'message': {'role':'assistant','content':'Done'}}
        with patch.object(core, '_consultar_com_recuperacao', side_effect=respond):
            core.enviar_mensagem('/skill example explain this')
            core.enviar_mensagem('Follow-up in the same workflow')
            self.assertIn('desativada', core.enviar_mensagem('/skill off example'))
            core.enviar_mensagem('Unrelated request')
        self.assertEqual(len(seen), 3)
        self.assertIn('WORKFLOW_MARKER', json.dumps(seen[0]))
        self.assertIn('WORKFLOW_MARKER', json.dumps(seen[1]))
        self.assertNotIn('WORKFLOW_MARKER', json.dumps(seen[2]))
        # Instructions never ride in the system prompt, so activating one keeps the cached prefix.
        self.assertFalse(any('WORKFLOW_MARKER' in m.get('content', '') for m in seen[0] if m.get('role') == 'system'))
        self.assertTrue(any(m.get('content') == '/skill example explain this' for m in seen[0]))

    def test_commands_list_and_missing_skill_do_not_infer_or_dispatch(self):
        core = VernaCore(None, persistir=False)
        with patch.object(core, '_consultar_com_recuperacao') as request:
            self.assertIn('/skill example', core.enviar_mensagem('/skills'))
            self.assertIn('not found', core.enviar_mensagem('/skill missing do this'))
            self.assertIn('/skill nome', core.enviar_mensagem('/skill'))
        request.assert_not_called()

    def test_at_mentions_stay_active_until_skills_off(self):
        (self.root/'review-code.md').write_text('---\ndescription: Review code\n---\nREVIEW_MARKER',encoding='utf-8')
        core=VernaCore(None,persistir=False);seen=[]
        def respond(payload,timeout):
            seen.append(json.loads(json.dumps(payload)))
            return {'message':{'role':'assistant','content':'Done'}}
        with patch.object(core,'_consultar_com_recuperacao',side_effect=respond),patch('App.verna_core.dispatch') as dispatch:
            core.enviar_mensagem('@example @review-code @file_ops inspect this')
            core.enviar_mensagem('Keep going')
            self.assertIn('example',core.enviar_mensagem('/skills off'))
            core.enviar_mensagem('A new request')
        for payload in seen[:2]:
            self.assertIn('WORKFLOW_MARKER',json.dumps(payload))
            self.assertIn('REVIEW_MARKER',json.dumps(payload))
        self.assertIn('file_ops',[t['function']['name'] for t in seen[0]['tools']])
        self.assertNotIn('WORKFLOW_MARKER',json.dumps(seen[2]))
        self.assertNotIn('REVIEW_MARKER',json.dumps(seen[2]))
        self.assertEqual(core.active_skills(),[])
        dispatch.assert_not_called()

    def test_skill_mentions_ignore_code_email_urls_and_longer_names(self):
        core=VernaCore(None,persistir=False)
        core._preparar_toolkit('user@example `@example` ```\n@example\n``` https://site/@example @example-other')
        self.assertEqual(core._active_skills,{})
        core._preparar_toolkit('@skill:example use this workflow')
        self.assertEqual(list(core._active_skills),['example'])

    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_at_mention_respects_workflow_budget_and_bridge_lists_metadata_only(self):
        for i in range(skills.MAX_ACTIVE+1):(self.root/f'small{i}.md').write_text('Instructions',encoding='utf-8')
        core=VernaCore(None,persistir=False)
        with patch.object(core,'_consultar_com_recuperacao') as request:
            result=core.enviar_mensagem(' '.join(f'@small{i}' for i in range(skills.MAX_ACTIVE+1))+' perform task')
        self.assertIn(f'limited to {skills.MAX_ACTIVE}',result);request.assert_not_called()
        from App.verna_ui_bridge import Api
        result=Api.__new__(Api).listar_skills()
        self.assertIn('example',[s['name'] for s in result['skills']])
        self.assertNotIn('WORKFLOW_MARKER',json.dumps(result))

    def test_model_read_activates_once_and_oldest_workflow_gives_way(self):
        core = VernaCore(None, persistir=False)
        core._preparar_toolkit('Use a workflow')
        first = tool_result.payload(core._executar_uma_chamada('skills', {'action':'read','name':'example'}))
        again = tool_result.payload(core._executar_uma_chamada('skills', {'action':'read','name':'example'}))
        self.assertIn('WORKFLOW_MARKER', first['content'])
        self.assertTrue(again['already_active']);self.assertNotIn('content', again)
        # Three large workflows fill the character budget; a fourth makes the oldest two give way.
        size = (skills.MAX_ACTIVE_CHARS - 100) // 3
        self.assertLessEqual(size, skills.MAX_SKILL_CHARS)
        for i in range(4):
            (self.root/f'large{i}.md').write_text('x'*size, encoding='utf-8')
        for i in range(3):
            core._activate_skill(f'large{i}')
        _, evicted = core._activate_skill('large3')
        self.assertEqual(evicted, ['example', 'large0'])
        self.assertEqual(list(core._active_skills), ['large1', 'large2', 'large3'])

    def test_reactivating_a_workflow_keeps_it_from_giving_way_first(self):
        core = VernaCore(None, persistir=False)
        limit = skills.MAX_ACTIVE
        for i in range(limit+1):
            (self.root/f'small{i}.md').write_text(f'Workflow {i}', encoding='utf-8')
        for i in range(limit):
            core._activate_skill(f'small{i}')
        core._activate_skill('small0')  # the coordinator is used again
        _, evicted = core._activate_skill(f'small{limit}')
        self.assertEqual(evicted, ['small1'])
        self.assertIn('small0', core._active_skills)
        self.assertEqual(sum('Workflow 0' in str(m.get('content')) for m in core.historico), 1)

    def test_catalog_is_listed_on_demand_without_loading_instruction_bodies(self):
        # The catalog no longer rides in the context: it was removed from the system
        # prompt to keep the cached prefix stable and short (tools/skill_router hints
        # per message instead). The model still browses it with skills(action="list").
        core = VernaCore(None, persistir=False)
        core._preparar_toolkit('Find a relevant workflow')
        context = json.dumps(core.historico)
        self.assertNotIn('Test workflow', context)
        self.assertNotIn('WORKFLOW_MARKER', context)
        listed = core._executar_uma_chamada('skills', {'action': 'list'})
        self.assertIn('Test workflow', listed)
        self.assertNotIn('WORKFLOW_MARKER', listed)
        self.assertEqual(core._active_skills, {})

    def test_model_loaded_body_stays_in_its_tool_result_until_released(self):
        self.file.write_text('---\ndescription: Test workflow\n---\n# Instructions\nWORKFLOW_MARKER\n'
                             + 'Step detail. ' * 800, encoding='utf-8')
        core = VernaCore(None, persistir=False)
        core._preparar_toolkit('Read a skill')
        core.historico.append({'role':'assistant','content':'','tool_calls':[
            {'id':'skill-call','function':{'name':'skills','arguments':{'action':'read','name':'example'}}}]})
        result = core._executar_uma_chamada('skills', {'action':'read','name':'example'})
        self.assertTrue(tool_result.normalize(result)['ok'])
        core.historico.append({'role':'tool','tool_name':'skills','tool_call_id':'skill-call','content':result})
        before = json.dumps(core.historico)
        core._preparar_toolkit('Next turn of the same workflow')
        self.assertIn('WORKFLOW_MARKER', json.dumps(core.historico))
        self.assertEqual(json.dumps(core.historico[:len(json.loads(before))]), before)  # append-only
        wire = lambda messages: json.dumps([{k: v for k, v in m.items() if not k.startswith('_')} for m in messages])
        sent = wire(core.historico)
        released = tool_result.payload(core._executar_uma_chamada('skills', {'action':'release','name':'example'}))
        self.assertTrue(released['released'])
        self.assertEqual(core._active_skills, {})
        # Releasing never rewrites what was already sent (that would make the server re-read it all).
        self.assertEqual(wire(core.historico), sent)
        self.assertFalse(any(core._skill_holder(m) for m in core.historico))
        # The released body goes the next time history is trimmed, before any live message is dropped.
        core._podar_historico(limit=10**6)
        self.assertIn('WORKFLOW_MARKER', json.dumps(core.historico))
        core.historico.append({'role': 'user', 'content': 'x' * 4000})
        core._podar_historico(limit=core._prompt_tokens(core.historico) - 200)
        self.assertNotIn('WORKFLOW_MARKER', json.dumps(core.historico))
        self.assertTrue(any(m.get('tool_call_id') == 'skill-call' for m in core.historico))
        self.assertTrue(any(m.get('content') == 'x' * 4000 for m in core.historico))

    def test_extra_skill_releases_oldest_and_edited_file_replaces_active_copy(self):
        core = VernaCore(None, persistir=False)
        limit = skills.MAX_ACTIVE
        for i in range(limit+1):
            (self.root/f'small{i}.md').write_text(f'Workflow {i}', encoding='utf-8')
        for i in range(limit):
            core._activate_skill(f'small{i}')
        _, evicted = core._activate_skill(f'small{limit}')
        self.assertEqual(evicted, ['small0'])
        self.assertEqual(list(core._active_skills), [f'small{i}' for i in range(1, limit+1)])
        self.assertNotIn('Workflow 0', json.dumps(core.historico))
        core._preparar_toolkit('/skill example first request')
        self.file.write_text('UPDATED_WORKFLOW', encoding='utf-8')
        core._preparar_toolkit('second request')
        self.assertIn('UPDATED_WORKFLOW', json.dumps(core.historico))
        self.assertNotIn('WORKFLOW_MARKER', json.dumps(core.historico))

    def test_skill_changes_never_touch_the_merged_system_prompt(self):
        # There is no catalog message any more (removed to keep the prefix stable and
        # short), so neither activation nor a new skill file can change the system prompt.
        from App.harness import merge_system_messages
        core = VernaCore(None, persistir=False)
        core._preparar_toolkit('First request')
        system = merge_system_messages(core.historico)[0]['content']
        core._preparar_toolkit('/skill example second request')
        core._preparar_toolkit('Third request')
        # Activation must not touch the merged system prompt llama.cpp caches.
        self.assertEqual(merge_system_messages(core.historico)[0]['content'], system)
        (self.root/'added.md').write_text('---\ndescription: Added later\n---\nAdded', encoding='utf-8')
        core._preparar_toolkit('Fourth request')
        self.assertEqual(merge_system_messages(core.historico)[0]['content'], system)
        self.assertNotIn('Added later', json.dumps(core.historico))
        self.assertIn('Added later', core._executar_uma_chamada('skills', {'action': 'list'}))

    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_bridge_lists_and_turns_off_active_skills_but_not_mid_reply(self):
        import threading
        from App.verna_ui_bridge import Api
        core = VernaCore(None, persistir=False)
        core._preparar_toolkit('/skill example do it')
        api = Api.__new__(Api)
        api._cores = {1: core}; api.conversation_id_ativa = 1
        api._state_lock = threading.RLock(); api._core_ativo = core
        self.assertEqual([s['name'] for s in api.listar_skills_ativas()], ['example'])
        self.assertFalse(api.desativar_skill('example')['ok'])
        api._core_ativo = None
        result = api.desativar_skill('example')
        self.assertTrue(result['ok']);self.assertEqual(result['active'], [])
        self.assertFalse(api.desativar_skill('example')['ok'])

    def write_trigger_skill(self, name, when, auto=False, body='TRIGGER_MARKER'):
        extra = '\nauto: true' if auto else ''
        (self.root/f'{name}.md').write_text(f'---\ndescription: Use when testing\nwhen: {when}{extra}\n---\n{body}', encoding='utf-8')

    def test_when_phrases_suggest_skills_ignoring_accents_code_and_commands(self):
        self.write_trigger_skill('debugging', 'failing test, nao funciona, traceback')
        self.write_trigger_skill('mail', 'gmail, caixa de entrada', auto=True)
        self.assertEqual(skills.read('debugging')['when'], ['failing test', 'nao funciona', 'traceback'])
        self.assertTrue(skills.read('mail')['auto']);self.assertFalse(skills.read('debugging')['auto'])
        found = skills.suggest('O login NÃO FUNCIONA e o traceback mostra um failing test')
        self.assertEqual(found[0]['name'], 'debugging')
        self.assertEqual(found[0]['matched'], ['failing test', 'nao funciona', 'traceback'])
        self.assertEqual([f['name'] for f in skills.suggest('veja minha caixa de entrada')], ['mail'])
        for text in ('use `traceback` as a name', '```\ntraceback\n```', '/skill debugging traceback',
                     'tracebacks are fine', 'gmailbox'):
            with self.subTest(text=text):
                self.assertEqual(skills.suggest(text), [])
        self.assertEqual(skills.suggest('a traceback', exclude={'debugging'}), [])
        # The model's catalog stays name + description; triggers are Verna's job.
        self.assertTrue(all(set(item) == {'name', 'description'} for item in skills.catalog()['skills']))

    def test_auto_skill_activates_on_match_but_suggest_only_skills_do_not(self):
        self.write_trigger_skill('mail', 'gmail', auto=True, body='MAIL_MARKER')
        self.write_trigger_skill('debugging', 'traceback', body='DEBUG_MARKER')
        core = VernaCore(None, persistir=False)
        core._preparar_toolkit('there is a traceback in the logs')
        self.assertEqual(core._active_skills, {})
        core._preparar_toolkit('check my gmail please')
        self.assertEqual(list(core._active_skills), ['mail'])
        self.assertIn('MAIL_MARKER', json.dumps(core.historico))
        fresh = VernaCore(None, persistir=False)
        fresh._preparar_toolkit('@example check my gmail')  # an explicit choice wins over auto
        self.assertEqual(list(fresh._active_skills), ['example'])

    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_bridge_suggests_matching_skills_except_active_and_auto_ones(self):
        import threading
        from App.verna_ui_bridge import Api
        self.write_trigger_skill('debugging', 'traceback')
        self.write_trigger_skill('mail', 'traceback', auto=True)
        core = VernaCore(None, persistir=False)
        api = Api.__new__(Api)
        api._cores = {1: core}; api.conversation_id_ativa = 1; api._state_lock = threading.RLock(); api._core_ativo = None
        self.assertEqual([s['name'] for s in api.sugerir_skills('got a traceback')], ['debugging'])
        core._activate_skill('debugging')
        self.assertEqual(api.sugerir_skills('got a traceback'), [])

    def test_restricted_integration_cannot_activate_unavailable_tool(self):
        core = VernaCore(None, persistir=False, tool_allowlist={'file_ops'})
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
        # Room for the compaction handoff: an offline cap below system size + 450 is raised
        # to keep one (see _podar_historico), which would make this check depend on prompt length.
        core.max_historico_tokens = core._tamanho_historico() + 600
        core.historico.append({'role':'user','content':'old data '*2000})
        core._mensagem_tarefa = {'role':'user','content':'current request'}
        core.historico.append(core._mensagem_tarefa)
        core._podar_historico()
        self.assertIn('WORKFLOW_MARKER', json.dumps(core.historico))
        self.assertLessEqual(core._tamanho_historico(), core.max_historico_tokens)

    def test_autonomous_mode_receives_explicit_workflow(self):
        core = VernaCore(None, persistir=False)
        result = {'message': {'role':'assistant','content':'','tool_calls':[{
            'function': {'name':'concluir_tarefa_autonoma','arguments':{'resumo':'Done','status':'completed'}}}]}}
        with patch.object(core, '_consultar_com_recuperacao', return_value=result) as request:
            core.enviar_mensagem_autonoma('/skill example do this')
        self.assertIn('WORKFLOW_MARKER', json.dumps(request.call_args.args[0]['messages']))


if __name__ == '__main__': unittest.main()

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())
