import json,struct,tempfile,unittest,copy
from pathlib import Path
from unittest.mock import patch,Mock
from tools.llamacpp_backend import model_library as library,factory
from tools.llamacpp_backend.runtime_supervisor import command

def gguf(path,architecture='qwen2',thinking=True,extra=None):
    values={'general.architecture':architecture,'general.name':'Fixture','tokenizer.chat_template':thinking if isinstance(thinking,str) else ('{{ enable_thinking }}' if thinking else '{{ messages }}'),architecture+'.block_count':12,architecture+'.context_length':8192}
    values.update(extra or {})
    def string(v):
        b=v.encode();return struct.pack('<Q',len(b))+b
    body=b'GGUF'+struct.pack('<IQQ',3,0,len(values))
    for k,v in values.items():body+=string(k)+(struct.pack('<I',8)+string(v) if isinstance(v,str) else struct.pack('<II',4,v))
    path.write_bytes(body)

import importlib.util

_HAS_WEBVIEW = importlib.util.find_spec('webview') is not None

class ModelLibraryTests(unittest.TestCase):
    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_qwen_effort_contract_reaches_ui_core_and_provider(self):
        from App.verna_core import VernaCore, opcoes_nivel_thinking
        from tools.llamacpp_backend.provider_client import LlamaCppClient
        from tools.llamacpp_backend.managed_client import ManagedClient
        template="{% if enable_thinking %}{% set resolved_reasoning_effort = reasoning_effort|default('xhigh') %}{% if resolved_reasoning_effort not in ('xhigh', 'medium', 'low') %}error{% endif %}{% endif %}"
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'qwen.gguf';gguf(p,thinking=template)
            info=library.metadata(p)
        self.assertEqual(info['thinking_values'],[False,'low','medium','xhigh'])
        self.assertEqual(info['thinking_default'],'medium')
        info['context']=8192
        with patch('tools.inference_backend.metadata',return_value=info):
            options=opcoes_nivel_thinking()
            self.assertEqual([o['value'] for o in options],['desligado','baixo','medio','muito_alto'])
            self.assertEqual(next(o['value'] for o in options if o['default']),'medio')
            core=VernaCore(None,persistir=False)
            self.assertEqual(core._opcoes_thinking(),('medium',8192))
            from App.verna_ui_bridge import Api
            api=Api.__new__(Api)
            api.nivel_thinking_atual='ligado';api._cores={1:core};api.conversation_id_ativa=1
            self.assertEqual(api.obter_nivel_thinking(),'medio')
            self.assertEqual(core.nivel_thinking,'medio')
            runtime={**info,'aliases':['fixture'],'server_alias':'fixture','draft_tokens':0}
            with LlamaCppClient('http://127.0.0.1',runtime) as client:
                for level,effort in [('baixo','low'),('medio','medium'),('muito_alto','xhigh')]:
                    core.definir_nivel_thinking(level)
                    think,_=core._opcoes_thinking()
                    body=client.build_request('fixture',[],think=think)
                    self.assertEqual(body['chat_template_kwargs'],{'enable_thinking':True,'reasoning_effort':effort})
                self.assertEqual(client.build_request('fixture',[])['chat_template_kwargs']['reasoning_effort'],'medium')
                self.assertEqual(client.build_request('fixture',[],think=False)['chat_template_kwargs'],{'enable_thinking':False})
                with self.assertRaises(ValueError):client.build_request('fixture',[],think='high')
            config={'feature_smoke_verified':True,'profiles':{'production_v5':{**info,'alias':'fixture'}}}
            shown=ManagedClient(None,config,None,10).show('fixture').model_dump()
            self.assertIn('thinking',shown['capabilities'])
            self.assertEqual(shown['thinking']['default'],'medium')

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
        with patch('tools.inference_backend.metadata',return_value={'context':8192,'thinking_values':[False]}):
            self.assertEqual(core._opcoes_thinking(),(False,8192))

    def test_metadata_reports_imatrix_recorded_by_llama_quantize(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'iq.gguf'
            gguf(p,extra={'quantize.imatrix.file':r'C:\quant\Inkling-2.imatrix','quantize.imatrix.dataset':'/data/calibration_datav3.txt',
                          'quantize.imatrix.entries_count':336,'quantize.imatrix.chunks_count':125})
            self.assertEqual(library.metadata(p)['imatrix'],{'file':'Inkling-2.imatrix','dataset':'calibration_datav3.txt','entries':336,'chunks':125})
            plain=Path(d)/'plain.gguf';gguf(plain)
            self.assertIsNone(library.metadata(plain)['imatrix'])

    def test_catalog_links_shipped_imatrix_and_never_lists_it_as_a_model(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);model=root/'Model-Q4_K_S.gguf'
            gguf(model,extra={'quantize.imatrix.file':'imatrix.gguf','quantize.imatrix.chunks_count':125})
            gguf(root/'imatrix.gguf',extra={'general.type':'imatrix','imatrix.chunk_count':125})
            config={'profiles':{'production_v5':{'model':str(model)}}}
            result=library.catalog(config)
            self.assertEqual([Path(m['path']).name for m in result['models']],['Model-Q4_K_S.gguf'])
            self.assertEqual(result['models'][0]['imatrix']['companion'],'imatrix.gguf')
            # Same name but another run's chunk count: not the matrix this quant used.
            gguf(root/'imatrix.gguf',extra={'general.type':'imatrix','imatrix.chunk_count':999})
            self.assertIsNone(library.catalog(config)['models'][0]['imatrix']['companion'])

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
            config={'host':'127.0.0.1','port':18547,'profiles':{'production_v5':{'model':str(root/'old.gguf')}},'embedding':{'model':str(root/'encoder.gguf')},'runtime_logs_root':str(root)}
            manager=Mock();manager.lease.side_effect=RuntimeError('Unsupported architecture')
            with patch.object(factory,'_config',config),patch.object(factory,'_manager',None),patch.object(factory,'_clients',[]),patch.object(factory,'RuntimeDriver'),patch.object(factory,'RuntimeSupervisor',return_value=manager):
                with self.assertRaises(RuntimeError):factory.select_model(str(p))
                self.assertIs(factory.configuration(),config);manager.close.assert_called_once()

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())
