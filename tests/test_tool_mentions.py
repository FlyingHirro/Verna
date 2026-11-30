import unittest
from unittest.mock import patch
from App.verna_core import VernaCore, TOOLS

class ToolMentionTests(unittest.TestCase):
    def test_mentions_load_exact_schemas_and_create_per_turn_instruction(self):
        core=VernaCore(None,persistir=False)
        core._preparar_toolkit('Use @spotify and @file_ops for this task')
        self.assertTrue({'spotify','file_ops'} <= core._loaded_tools)
        schemas=core._model_tools(TOOLS)
        self.assertIn(next(t for t in TOOLS if t['function']['name']=='spotify'),schemas)
        notes=[m for m in core.historico if m.get('_requested_tools')]
        self.assertEqual(len(notes),1);self.assertIn('spotify',notes[0]['content'])
        # Runtime data, never folded into the (cached) system prompt.
        self.assertEqual(notes[0]['role'],'user')
        from App.harness import merge_system_messages
        system=merge_system_messages(core.historico)[0]['content']
        self.assertNotIn('explicitly selected',system)
        core._preparar_toolkit('An unrelated next request')
        # The earlier note stays where it was (append-only prompt); no new note is added.
        self.assertEqual([m for m in core.historico if m.get('_requested_tools')],notes)
        self.assertIsNone(core._requested_note)
        self.assertEqual(merge_system_messages(core.historico)[0]['content'],system)

    def test_emails_code_unknown_and_restricted_tools_are_ignored(self):
        core=VernaCore(None,persistir=False)
        core._preparar_toolkit('user@spotify and `@file_ops` and ```\n@read_file\n``` @unknown_tool')
        self.assertEqual(core._loaded_tools,set())
        core=VernaCore(None,persistir=False,tool_allowlist={'file_ops'})
        core._preparar_toolkit('@write_file @file_ops')
        self.assertEqual(core._loaded_tools,{'file_ops'})

    def test_requested_tool_survives_context_pruning(self):
        core=VernaCore(None,persistir=False)
        core._preparar_toolkit('@spotify play something')
        core.historico.append({'role':'user','content':'old '*15000})
        core.historico.append({'role':'user','content':'current request'})
        core._mensagem_tarefa=core.historico[-1]
        core._podar_historico()
        self.assertTrue(any(m.get('_requested_tools') for m in core.historico))

    def test_named_tool_definitions_preload_without_execution_or_permission_expansion(self):
        core=VernaCore(None,persistir=False,tool_allowlist={'load_tools','update_plan','file_ops'})
        with patch('App.verna_core.dispatch') as dispatch:
            core._preparar_toolkit('Create update_plan and use file_ops; run_tests is unavailable here.')
        self.assertTrue({'update_plan','file_ops'} <= core._loaded_tools)
        self.assertNotIn('run_tests',core._loaded_tools)
        dispatch.assert_not_called()

    def test_selected_tool_is_present_in_first_actual_model_payload(self):
        core=VernaCore(None,persistir=False)
        def response(payload,timeout):
            self.assertIn('spotify',[t['function']['name'] for t in payload['tools']])
            self.assertTrue(any('explicitly selected' in m.get('content','') and 'spotify' in m['content'] for m in payload['messages']))
            return {'message':{'role':'assistant','content':'Which track?'}}
        with patch.object(core,'_consultar_com_recuperacao',side_effect=response):
            self.assertEqual(core.enviar_mensagem('@spotify play music'),'Which track?')

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())
