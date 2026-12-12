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


def mode_folder(mode):
    return 'runs-' + (mode or 'default')


def factory_profile(config,path):
    from tools.llamacpp_backend.model_library import profile
    return profile({**config,'profiles':{}},path)


import importlib.util

_HAS_WEBVIEW = importlib.util.find_spec('webview') is not None

class SettingsTests(unittest.TestCase):
    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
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
        for key,value in [('default_draft',True),('default_draft',17),('default_context',1048577),('default_context',511)]:
            invalid=copy.deepcopy(c);invalid[key]=value
            with self.subTest(key=key,value=value),self.assertRaises(ValueError):settings.validate(invalid)
        for key,value in [('ubatch_size',2048),('gpu_layers',-1),('flash_attention','yes')]:
            invalid=copy.deepcopy(c);invalid['runtime'][key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):settings.validate(invalid)
        c['generation']['temperature']=float('nan')
        with self.assertRaises(ValueError):settings.validate(c)

    def test_weights_load_into_runtime_buffers_by_default(self):
        # mmap'd weights hung ROCm decode forever in hipStreamSynchronize; 'none' did not.
        c = configuration(Path('.'))
        args = command(c)
        self.assertEqual(args[args.index('--load-mode') + 1], 'none')
        c['runtime']['load_mode'] = 'mmap'
        args = command(settings.validate(c))
        self.assertEqual(args[args.index('--load-mode') + 1], 'mmap')
        c['runtime']['load_mode'] = 'no-mmap'
        with self.assertRaisesRegex(ValueError, 'carregamento'):
            settings.validate(c)

    def test_embedding_runner_uses_the_same_load_mode(self):
        from tools.llamacpp_backend import runtime_supervisor
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            c = configuration(root)
            c.update(executable_sha256='x', embedding={'model': str(root / 'e.gguf'), 'model_sha256': 'y',
                                                       'alias': 'embed', 'port': 18548})
            for mode, expected in ((None, 'none'), ('mlock', 'mlock')):
                if mode:
                    c['runtime']['load_mode'] = mode
                driver = runtime_supervisor.EmbeddingRuntimeDriver(c, root / mode_folder(mode))
                with patch.object(driver, 'verify'), patch.object(runtime_supervisor, 'port_free'), \
                        patch.object(runtime_supervisor.subprocess, 'Popen', side_effect=RuntimeError('stop')):
                    with self.assertRaisesRegex(RuntimeError, 'stop'):
                        driver.start((2048, 0), lambda: None)
                args = json.loads(next((root / mode_folder(mode)).glob('*/command.json')).read_text())
                with self.subTest(mode=mode):
                    self.assertEqual(args[args.index('--load-mode') + 1], expected)
                    # -ngl 0 alone still left 6 GPU queues open for the server's life; on
                    # 2026-12-11 the GPU firmware hung removing one of them (MES REMOVE_QUEUE).
                    self.assertEqual(args[args.index('--device') + 1], 'none')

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
                self.assertNotIn('model_settings',factory.configuration())

    def test_settings_are_universal_and_only_companion_files_follow_the_model(self):
        from tests.test_model_library import gguf
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'a').mkdir();(root/'b').mkdir()
            first,second=root/'a'/'first.gguf',root/'b'/'second.gguf'
            gguf(first);gguf(second)
            (root/'b'/'mmproj-second.gguf').write_bytes(b'projector')
            c=configuration(root);c['models_directory']=str(root)
            c['profiles']={'chat':{**factory_profile(c,first)}}
            c.update(default_context=65536,draft=str(root/'a'/'helper.gguf'),draft_sha256='x',projector='old.gguf',projector_sha256='y')
            c['runtime']['batch_size']=2048;c['generation']['temperature']=.3
            c['model_settings']={'stale':{}}
            target=root/'settings.json'
            good=Mock();good.lease.return_value=contextlib.nullcontext({})
            with patch.object(factory,'_config',c),patch.object(factory,'_clients',[]),patch.object(factory,'_manager',None),                  patch.object(factory,'_embedding_manager',None),patch.object(factory,'configuration_path',return_value=target),                  patch.object(factory,'_new_manager',return_value=good):
                factory.select_model(str(second))
                saved=factory.configuration()
            self.assertEqual((saved['default_context'],saved['runtime']['batch_size'],saved['generation']['temperature']),(65536,2048,.3))
            self.assertNotIn('draft',saved);self.assertNotIn('model_settings',saved)
            self.assertEqual(Path(saved['projector']).name,'mmproj-second.gguf')
            # The fixture model is trained on 8192 tokens: the universal 65536 is kept but runs at 8192.
            self.assertEqual(settings.context_window(saved),8192)
            good.lease.assert_called_with(8192,0)

    def _library(self, root):
        from tests.test_model_library import gguf
        (root/'a').mkdir();(root/'b').mkdir()
        first,second=root/'a'/'first.gguf',root/'b'/'second.gguf'
        gguf(first);gguf(second,extra={'qwen2.block_count':40,'qwen2.context_length':131072})
        (root/'b'/'mmproj-second.gguf').write_bytes(b'projector')
        c=configuration(root);c['models_directory']=str(root);c['default_draft']=0
        c['profiles']={'chat':{**factory_profile(c,first)}}
        return c,first,second

    def _patched(self, stack, c, target, manager, running=None):
        """Isolate the factory; returns the _new_manager mock (one call = one server start)."""
        for name,value in (('_config',c),('_clients',[]),('_manager',running),('_embedding_manager',None)):
            stack.enter_context(patch.object(factory,name,value))
        stack.enter_context(patch.object(factory,'configuration_path',return_value=target))
        return stack.enter_context(patch.object(factory,'_new_manager',return_value=manager))

    def test_new_model_and_its_load_settings_apply_in_one_load(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);c,first,second=self._library(root);target=root/'settings.json'
            running=Mock();good=Mock();good.lease.return_value=contextlib.nullcontext({})
            with contextlib.ExitStack() as stack:
                start=self._patched(stack,c,target,good,running)
                factory.update_settings({'expected_model':str(first),'model':str(second),'context':65536,
                                         'runtime':{'gpu_layers':20,'batch_size':512,'ubatch_size':256}})
                saved=factory.configuration()
            # The previous server stops once and the new model starts once, already with the new settings.
            running.close.assert_called_once();start.assert_called_once()
            good.lease.assert_called_once_with(65536,0)
            self.assertEqual(settings.chat_profile(saved)['model'],str(second.resolve()))
            self.assertEqual((saved['runtime']['gpu_layers'],saved['runtime']['batch_size']),(20,512))
            self.assertEqual(Path(saved['projector']).name,'mmproj-second.gguf')
            self.assertEqual(settings.chat_profile(json.loads(target.read_text()))['model'],str(second.resolve()))

    def test_files_chosen_with_a_new_model_override_its_detected_companions(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);c,first,second=self._library(root);target=root/'settings.json'
            chosen=root/'b'/'vision.gguf';chosen.write_bytes(b'other projector')
            good=Mock();good.lease.return_value=contextlib.nullcontext({})
            with contextlib.ExitStack() as stack:
                self._patched(stack,c,target,good)
                factory.update_settings({'model':str(second),'projector':str(chosen)})
                self.assertEqual(factory.configuration()['projector'],str(chosen.resolve()))

    def test_save_without_loading_persists_and_stops_the_stale_server(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);c,first,second=self._library(root);target=root/'settings.json'
            running=Mock();fresh=Mock()
            with contextlib.ExitStack() as stack:
                start=self._patched(stack,c,target,fresh,running)
                factory.update_settings({'model':str(second),'context':16384,'load':False})
                start.assert_not_called();running.close.assert_called_once()
                self.assertIsNone(factory._manager)
                self.assertEqual(factory.configuration()['default_context'],16384)
                self.assertEqual(settings.chat_profile(json.loads(target.read_text()))['model'],str(second.resolve()))
                with self.assertRaisesRegex(ValueError,'load'):factory.update_settings({'load':'yes'})

    def test_loading_unchanged_settings_reuses_the_running_server(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);c,first,second=self._library(root);target=root/'settings.json'
            running=Mock();running.lease.return_value=contextlib.nullcontext({})
            with contextlib.ExitStack() as stack:
                start=self._patched(stack,c,target,Mock(),running)
                snapshot=factory.runtime_settings()
                factory.update_settings({'expected_model':str(first),'model':str(first),'context':snapshot['launch']['context_requested'],
                                         'runtime':snapshot['runtime'],'generation':snapshot['generation'],'port':snapshot['port']})
            start.assert_not_called();running.close.assert_not_called();running.lease.assert_called_once()
            self.assertFalse(target.exists())

    def test_preview_describes_an_unloaded_model_without_hashing_saving_or_loading(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);c,first,second=self._library(root);target=root/'settings.json'
            with contextlib.ExitStack() as stack:
                start=self._patched(stack,c,target,Mock())
                with patch.object(settings,'file_hash',side_effect=AssertionError('hashed')):
                    preview=factory.preview_settings({'model':str(second),'context':200000,'expected_model':'stale','load':True})
                    invalid=factory.preview_settings({'model':str(second),'runtime':{'batch_size':64,'ubatch_size':128}})
                start.assert_not_called()
                self.assertEqual(settings.chat_profile(factory.configuration())['model'],str(first))
            self.assertFalse(target.exists())
            self.assertEqual((preview['model_layers'],preview['max_context']),(40,131072))
            self.assertEqual(Path(preview['projector']).name,'mmproj-second.gguf')
            self.assertEqual((preview['launch']['context'],preview['launch']['context_requested']),(131072,200000))
            self.assertIsNone(preview['error'])
            self.assertIn('Microbatch',invalid['error'])

    def test_first_setup_can_choose_runtime_and_model_in_one_apply(self):
        from tests.test_model_library import gguf
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);model=root/'first.gguf';gguf(model)
            server,backend=root/'llama-server.exe',root/'ggml.dll'
            for binary in (server,backend):binary.write_bytes(b'fixture')
            c=settings.migrate({'host':'127.0.0.1','port':18547,'models_directory':str(root),'runtime_logs_root':str(root)})
            good=Mock();good.lease.return_value=contextlib.nullcontext({})
            with contextlib.ExitStack() as stack:
                start=self._patched(stack,c,root/'settings.json',good)
                with self.assertRaisesRegex(ValueError,'executável|executable'):factory.update_settings({'model':str(model)})
                factory.update_settings({'expected_model':None,'model':str(model),'executable':str(server),'backend':str(backend)})
                start.assert_called_once()
                self.assertEqual(settings.chat_profile(factory.configuration())['model'],str(model.resolve()))

    def test_draft_setting_is_kept_but_inactive_on_models_that_cannot_use_it(self):
        c=configuration(Path('.'))
        self.assertEqual(settings.draft_status(c),(2,None))
        c['profiles']['chat']['mtp_layers']=0
        tokens,reason=settings.draft_status(c)
        self.assertEqual(tokens,0);self.assertIn('MTP',reason)
        self.assertEqual(settings.validate(c)['default_draft'],2)

    def test_inkling_expert_offload_is_ignored_on_other_architectures(self):
        c=configuration(Path('.'));c['runtime'].update(inkling2_cpu_non_loop_experts=True,gpu_layers='auto')
        settings.validate(c)
        self.assertNotIn('--override-tensor',command(c))

    def test_model_changes_are_blocked_while_a_client_is_open(self):
        client=Mock(cancelled=threading.Event())
        with patch.object(factory,'_clients',[client]):
            with self.assertRaisesRegex(RuntimeError,'Aguarde'):factory.unload_model()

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
        self.assertEqual(inner.chat.call_args.kwargs['options']['num_predict'],32768)
        client.chat(model='default',messages=[],options={'num_ctx':4096})
        self.assertEqual(supervisor.lease.call_args.args[:2],(8192,2))
        client._client.close()


if __name__=='__main__':unittest.main()

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())
