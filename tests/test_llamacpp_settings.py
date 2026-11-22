"""Settings transactions and process recovery, without loading real weights."""
import contextlib
import copy
import json
import re
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tools.llamacpp_backend import factory, settings
from tools.llamacpp_backend.managed_client import ManagedClient
from tools.llamacpp_backend.runtime_supervisor import RuntimeSupervisor, command


def configuration(root):
    return settings.migrate({'host':'127.0.0.1','port':18547,'default_context':8192,'default_draft':2,
        'runtime_logs_root':str(root),'executable':'llama-server','profiles':{'production_v5':{
        'model':str(root/'qwen.gguf'),'alias':'qwen','context':32768,'mtp_layers':1,'architecture':'qwen35',
        'thinking_values':[False,'low','medium'],'thinking_default':'medium'}}})


class SettingsTests(unittest.TestCase):
    def test_first_configuration_can_select_directory_runtime_and_model_through_bridge(self):
        from App.verna_ui_bridge import Api
        from tests.test_model_library import gguf
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            target = root / 'config' / 'llamacpp.json'
            model, server, backend = (root / name for name in ('first.gguf', 'llama-server.exe', 'ggml-test.dll'))
            gguf(model)
            for binary in (server, backend):
                binary.write_bytes(b'fixture')
            bridge = object.__new__(Api)
            bridge._window = Mock()
            bridge._window.create_file_dialog.side_effect = [[str(root)], [str(server)], [str(backend)]]
            bridge._envio_lock = threading.Lock()
            bridge._cores = {}
            manager = Mock()
            manager.lease.return_value = contextlib.nullcontext({})
            with patch.object(factory, '_config', None), patch.object(factory, '_manager', None), \
                 patch.object(factory, '_embedding_manager', None), patch.object(factory, '_clients', []), \
                 patch.object(factory, 'configuration_path', return_value=target), \
                 patch.object(factory, '_new_manager', return_value=manager) as start:
                self.assertEqual(bridge.listar_modelos()['models'], [])
                self.assertIsNone(bridge.obter_configuracao_modelo()['model_path'])
                self.assertFalse(target.exists())
                self.assertEqual(bridge.escolher_pasta_modelos()['models'][0]['path'], str(model))
                self.assertFalse(bridge.selecionar_modelo(str(model))['ok'])
                self.assertTrue(bridge.salvar_configuracao_modelo({
                    'expected_model': None,
                    'executable': bridge.escolher_arquivo_modelo('executable'),
                    'backend': bridge.escolher_arquivo_modelo('backend'),
                    'generation': {'temperature': .5}, 'embedding_model': '',
                    'embedding_context': 2048, 'embedding_port': 18548})['ok'])
                start.assert_not_called()
                self.assertNotIn('embedding', json.loads(target.read_text()))
                self.assertTrue(bridge.selecionar_modelo(str(model))['ok'])
                start.assert_called_once()
                self.assertEqual(bridge.obter_configuracao_modelo()['model_path'], str(model))
                self.assertEqual(bridge.obter_configuracao_modelo()['context'], 8192)
                self.assertEqual(factory.configuration()['generation']['temperature'], .5)
                self.assertEqual(settings.chat_profile(json.loads(target.read_text()))['model'], str(model))

    def test_integrated_mtp_needs_no_separate_draft_and_count_reaches_command(self):
        c=configuration(Path('.'))
        args=command(c)
        self.assertEqual(args[args.index('--spec-draft-n-max')+1],'2')
        self.assertEqual(args[args.index('--spec-type')+1],'draft-mtp')
        self.assertNotIn('--spec-draft-model',args)
        c['default_draft']=0
        self.assertEqual(command(c)[-2:],['--spec-type','none'])
        c['default_draft']=2;c['profiles']['chat']['mtp_layers']=0
        with self.assertRaisesRegex(ValueError,'não contém MTP'):command(c)
        c['draft']='small.gguf'
        self.assertIn('draft-simple',command(c))
        c['profiles']['chat']['architecture']='gemma4'
        self.assertIn('draft-mtp',command(c))

    def test_invalid_numbers_and_runtime_combinations_are_rejected_before_loading(self):
        c=configuration(Path('.'))
        for key,value in [('default_draft',True),('default_draft',17),('default_context',32769)]:
            invalid=copy.deepcopy(c);invalid[key]=value
            with self.subTest(key=key,value=value),self.assertRaises(ValueError):settings.validate(invalid)
        for key,value in [('ubatch_size',2048),('gpu_layers',-1),('flash_attention','yes')]:
            invalid=copy.deepcopy(c);invalid['runtime'][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):settings.validate(invalid)
        c['generation']['temperature']=float('nan')
        with self.assertRaises(ValueError):settings.validate(c)

    def test_inkling_expert_offload_keeps_repeated_blocks_on_gpu(self):
        c = configuration(Path('.'))
        c['default_draft'] = 0
        p = settings.chat_profile(c)
        p['architecture'] = 'inkling2_loop'
        self.assertNotIn('--override-tensor', command(c))

        c['runtime'].update(inkling2_cpu_non_loop_experts=True, gpu_layers=99, ubatch_size=256)
        args = command(settings.validate(c))
        pattern, device = args[args.index('--override-tensor') + 1].split('=')
        self.assertEqual(device, 'CPU')
        self.assertEqual([block for block in range(24) if re.fullmatch(pattern, f'blk.{block}.ffn_up_exps')],
                         [*range(6), *range(18, 24)])

        c['runtime']['gpu_layers'] = 'auto'
        with self.assertRaises(ValueError):
            settings.validate(c)

    def test_failed_apply_does_not_save_or_change_config_and_can_be_retried(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);c=configuration(root);before=copy.deepcopy(c)
            old=Mock();failed=Mock();failed.lease.side_effect=ValueError('Unsupported cache')
            good=Mock();good.lease.return_value=contextlib.nullcontext({})
            target=root/'settings.json';settings.save(target,c)
            with patch.object(factory,'_config',c),patch.object(factory,'_clients',[]),patch.object(factory,'_manager',old), \
                 patch.object(factory,'_embedding_manager',None),patch.object(factory,'configuration_path',return_value=target), \
                 patch.object(factory,'_new_manager',side_effect=[failed,good]):
                with self.assertRaisesRegex(ValueError,'Unsupported'):factory.update_settings({'draft_tokens':3})
                self.assertEqual(factory.configuration(),before)
                self.assertEqual(json.loads(target.read_text()),before)
                failed.close.assert_called_once()
                factory.update_settings({'draft_tokens':4,'generation':{'temperature':.4}})
                self.assertEqual(factory.configuration()['default_draft'],4)
                self.assertEqual(factory.configuration()['generation']['temperature'],.4)
                self.assertIn(str((root/'qwen.gguf').resolve()),factory.configuration()['model_settings'])

    def test_per_model_settings_restore_context_draft_and_companions(self):
        c=configuration(Path('.'));c['draft']='helper.gguf';settings.remember_model(c)
        old=copy.deepcopy(c['profiles']['chat'])
        other={**old,'model':'other.gguf','context':131072}
        c['profiles']={'chat':other}
        self.assertFalse(settings.restore_model(c,other))
        self.assertEqual(c['default_context'],32768)
        self.assertEqual(c['default_draft'],0)
        self.assertNotIn('draft',c)
        c['profiles']={'chat':old}
        self.assertTrue(settings.restore_model(c,old))
        self.assertEqual((c['default_context'],c['default_draft'],c['draft']),(8192,2,'helper.gguf'))

    def test_model_changes_are_blocked_while_a_client_is_open(self):
        client=Mock(cancelled=threading.Event())
        with patch.object(factory,'_clients',[client]):
            with self.assertRaisesRegex(RuntimeError,'Aguarde'):factory.unload_model()

    def test_replacing_weights_at_the_same_path_does_not_reuse_stale_draft_settings(self):
        c=configuration(Path('.'));c['profiles']['chat']['model_sha256']='old';settings.remember_model(c)
        replacement={**c['profiles']['chat'],'model_sha256':'new','mtp_layers':0}
        self.assertFalse(settings.restore_model(c,replacement))
        self.assertEqual(c['default_draft'],0)

    def test_missing_selected_gguf_does_not_disable_the_settings_or_library(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);c=configuration(root);target=root/'config/llamacpp.json';settings.save(target,c)
            with patch.object(factory,'_config',None),patch.object(factory,'configuration_path',return_value=target), \
                 patch.object(factory,'_manager',None):
                loaded=factory.configuration()
                self.assertIn('model_metadata_error',loaded)
                self.assertIn('model_path',factory.runtime_settings())

    def test_failed_start_releases_guard_and_next_lease_can_recover(self):
        driver=Mock();driver.start.side_effect=[ValueError('bad draft'),'runtime']
        manager=RuntimeSupervisor(driver)
        with self.assertRaises(ValueError):
            with manager.lease(8192,2):pass
        driver.release_guard.assert_called_once()
        with manager.lease(8192,0):pass
        self.assertIsNone(manager.fault)
        self.assertEqual(manager.key,(8192,0))
        manager.close()

    def test_managed_client_honors_draft_without_a_separate_file_and_sampling(self):
        c=configuration(Path('.'));supervisor=Mock()
        supervisor.lease.return_value=contextlib.nullcontext({'url':'http://127.0.0.1'})
        inner=Mock();inner.__enter__=Mock(return_value=inner);inner.__exit__=Mock()
        client=ManagedClient(supervisor,c,5,client_class=Mock(return_value=inner))
        client.chat(model='default',messages=[])
        self.assertEqual(supervisor.lease.call_args.args[:2],(8192,2))
        self.assertEqual(inner.chat.call_args.kwargs['options']['temperature'],.7)
        self.assertEqual(inner.chat.call_args.kwargs['options']['num_predict'],4096)
        client.chat(model='default',messages=[],options={'num_ctx':4096})
        self.assertEqual(supervisor.lease.call_args.args[:2],(8192,2))
        client._client.close()


if __name__=='__main__':unittest.main()
