import json,struct,tempfile,unittest,copy
from pathlib import Path
from unittest.mock import patch,Mock
from tools.llamacpp_backend import model_library as library,factory
from tools.llamacpp_backend.runtime_supervisor import command

def gguf(path,architecture='qwen2',thinking=True):
    values={'general.architecture':architecture,'general.name':'Fixture','tokenizer.chat_template':'{{ enable_thinking }}' if thinking else '{{ messages }}',architecture+'.block_count':12,architecture+'.context_length':8192}
    def string(v):
        b=v.encode();return struct.pack('<Q',len(b))+b
    body=b'GGUF'+struct.pack('<IQQ',3,0,len(values))
    for k,v in values.items():body+=string(k)+(struct.pack('<I',8)+string(v) if isinstance(v,str) else struct.pack('<II',4,v))
    path.write_bytes(body)

class ModelLibraryTests(unittest.TestCase):
    def test_unload_releases_chat_runtime_and_keeps_selection(self):
        manager = Mock()
        config = {'selected': 'fixture'}
        with patch.object(factory, '_manager', manager), patch.object(factory, '_clients', []), patch.object(factory, '_config', config):
            self.assertTrue(factory.unload_model()['unloaded'])
            manager.close.assert_called_once()
            self.assertIsNone(factory._manager)
            self.assertIs(factory._config, config)
            self.assertTrue(factory.unload_model()['unloaded'])

    def test_unload_rejects_active_requests(self):
        manager = Mock(); client = Mock(); client.cancelled.is_set.return_value = False
        with patch.object(factory, '_manager', manager), patch.object(factory, '_clients', [client]):
            with self.assertRaises(RuntimeError):factory.unload_model()
            manager.close.assert_not_called()
            self.assertIs(factory._manager, manager)

    def test_core_uses_selected_context_and_supported_thinking_values(self):
        from App.verna_core import VernaCore
        core=VernaCore(None,persistir=False,nivel_thinking='alto')
        with patch('tools.model_config.BACKEND','llamacpp'),patch.object(factory,'metadata',return_value={'context':8192,'thinking_values':[False]}):
            self.assertEqual(core._opcoes_thinking(),(False,8192))

    def test_metadata_discovers_family_layers_context_and_thinking(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'qwen.gguf';gguf(p)
            m=library.metadata(p)
            self.assertEqual((m['architecture'],m['layers'],m['context'],m['thinking_values']),('qwen2',12,8192,[False,True]))
            gguf(p,thinking=False)
            self.assertEqual(library.metadata(p)['thinking_values'],[False])
            p.write_bytes(b'GGUF')
            with self.assertRaises(ValueError):library.metadata(p)

    def test_catalog_excludes_helpers_and_rejects_outside_paths(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/'chat.gguf';gguf(p);projector=root/'mmproj.gguf';gguf(projector)
            (root/'broken.gguf').write_bytes(b'invalid')
            config={'profiles':{'production_v5':{'model':str(p)}},'projector':str(projector),'embedding':{'model':str(root/'encoder.gguf')}}
            result=library.catalog(config)
            self.assertEqual(len(result['models']),1);self.assertTrue(result['models'][0]['selected']);self.assertEqual(len(result['errors']),1)
            with self.assertRaises(ValueError):library.profile(config,root.parent/'outside.gguf')

    def test_command_uses_optional_vision_and_draft(self):
        config={'host':'127.0.0.1','port':18547,'executable':'llama-server','profiles':{'production_v5':{'model':'qwen.gguf','alias':'qwen','runtime_context':8192,'runtime_draft':0}}}
        args=command(config,'production_v5')
        self.assertNotIn('--mmproj',args);self.assertNotIn('--spec-draft-model',args);self.assertIn('8192',args)

    def test_selection_failure_keeps_configuration_and_releases_runtime(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p=root/'new.gguf';gguf(p)
            config={'profiles':{'production_v5':{'model':str(root/'old.gguf')}},'embedding':{'model':str(root/'encoder.gguf')},'runtime_logs_root':str(root)}
            manager=Mock();manager.lease.side_effect=RuntimeError('Unsupported architecture')
            with patch.object(factory,'_config',config),patch.object(factory,'_manager',None),patch.object(factory,'_clients',[]),patch.object(factory,'WindowsRuntimeDriver'),patch.object(factory,'RuntimeSupervisor',return_value=manager):
                with self.assertRaises(RuntimeError):factory.select_model(str(p))
                self.assertIs(factory.configuration(),config);manager.close.assert_called_once()
