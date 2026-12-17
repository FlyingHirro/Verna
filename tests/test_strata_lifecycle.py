"""Strata preset lifecycle and backend factory; CLI and HTTP are mocked."""
import json
import os
import threading
import time
import unittest
from unittest.mock import patch

import httpx

from tools.strata_backend import cli, lifecycle
from tools.strata_backend.cli import StrataError

PROPS = {'default_generation_settings': {'n_ctx': 65536, 'params': {}}, 'model_alias': 'qwen-flash',
         'chat_template': '{{ enable_thinking }}', 'chat_template_caps': {'supports_tools': True},
         'modalities': {'vision': False}}
MODELS = {'object': 'list', 'data': [{'id': 'qwen-flash'}]}
NO_PRESET_ERROR = ('Strata não está rodando. Inicie um modelo no app Strata ou escolha um preset nas Configurações.'
                   if os.name == 'nt' else
                   'Strata não está rodando. Inicie um modelo no app Strata ou escolha um preset '
                   '(verna --setup --strata-preset NOME).')


def config(preset=None, url=None, api_key=None):
    return lambda: {'backend': 'strata', 'strata': {'preset': preset, 'cli': None, 'url': url, 'api_key': api_key}}


class FakeServer:
    """Answers /v1/models and /props once `up` is set; records auth headers."""
    def __init__(self, up=True, key=None):
        self.up, self.key, self.seen = up, key, []

    def handler(self, request):
        self.seen.append((request.url.path, request.headers.get('authorization')))
        if not self.up:
            raise httpx.ConnectError('refused', request=request)
        if self.key and request.headers.get('authorization') != f'Bearer {self.key}':
            return httpx.Response(401, json={'error': {'message': 'missing or wrong API key'}})
        if request.url.path == '/v1/models':
            return httpx.Response(200, json=MODELS)
        if request.url.path == '/props':
            return httpx.Response(200, json=PROPS)
        return httpx.Response(404)

    def http(self):
        return httpx.Client(transport=httpx.MockTransport(self.handler))


class LifecycleTests(unittest.TestCase):
    def make(self, server, reader):
        return lifecycle.Lifecycle(config_reader=reader, http_factory=server.http, sleep=lambda s: None)

    def test_connects_to_running_preset_without_launching(self):
        server = FakeServer()
        rows = [{'name': 'office', 'profile': 'launch-office', 'state': 'ready', 'url': 'http://127.0.0.1:8080'}]
        with patch.object(cli, 'running', return_value=rows), patch.object(cli, 'show_key', return_value=None), \
             patch.object(cli, 'run_json') as run:
            connection = self.make(server, config(preset='Office')).connection()
        run.assert_not_called()
        self.assertEqual(connection['url'], 'http://127.0.0.1:8080')
        self.assertFalse(connection['started_by_verna'])
        self.assertEqual(connection['runtime']['context'], 65536)

    def test_launches_preset_when_not_running_and_marks_ours(self):
        server = FakeServer()
        launched = {'ok': True, 'urls': ['http://192.168.0.2:8090', 'http://127.0.0.1:8090/v1'], 'reused': False}
        with patch.object(cli, 'running', return_value=[]), patch.object(cli, 'show_key', return_value='sk-9'), \
             patch.object(cli, 'run_json', return_value=launched) as run:
            connection = self.make(server, config(preset='Office')).connection()
        self.assertEqual(run.call_args[0][0], ['launch', '--preset', 'Office', '--no-tui', '--yes'])
        self.assertEqual(connection['url'], 'http://127.0.0.1:8090')
        self.assertEqual(connection['api_key'], 'sk-9')
        self.assertTrue(connection['started_by_verna'])

    def test_reused_launch_is_not_ours(self):
        server = FakeServer()
        launched = {'ok': True, 'urls': ['http://127.0.0.1:8090'], 'reused': True}
        with patch.object(cli, 'running', return_value=[]), patch.object(cli, 'show_key', return_value=None), \
             patch.object(cli, 'run_json', return_value=launched):
            self.assertFalse(self.make(server, config(preset='Office')).connection()['started_by_verna'])

    def test_no_preset_and_nothing_running_raises_clear_error(self):
        with patch.object(cli, 'running', return_value=[]), patch.object(cli, 'run_json') as run:
            with self.assertRaises(StrataError) as caught:
                self.make(FakeServer(), config()).connection()
        run.assert_not_called()
        self.assertEqual(str(caught.exception), NO_PRESET_ERROR)

    def test_without_preset_uses_any_ready_instance(self):
        rows = [{'name': 'a', 'state': 'starting', 'url': 'http://127.0.0.1:1'},
                {'name': 'b', 'state': 'ready', 'url': 'http://127.0.0.1:8080'}]
        with patch.object(cli, 'running', return_value=rows), patch.object(cli, 'show_key', return_value=None):
            self.assertEqual(self.make(FakeServer(), config()).connection()['url'], 'http://127.0.0.1:8080')

    def test_stop_if_ours_leaves_foreign_instance(self):
        rows = [{'name': 'office', 'state': 'ready', 'url': 'http://127.0.0.1:8080'}]
        with patch.object(cli, 'running', return_value=rows), patch.object(cli, 'show_key', return_value=None), \
             patch.object(cli, 'run_json') as run, patch.object(cli, 'stop') as stop:
            life = self.make(FakeServer(), config(preset='Office'))
            life.connection()
            life.stop_if_ours()
        run.assert_not_called()
        stop.assert_not_called()

    def test_stop_if_ours_stops_instance_we_started(self):
        launched = {'ok': True, 'urls': ['http://127.0.0.1:8090'], 'reused': False}
        with patch.object(cli, 'running', return_value=[]), patch.object(cli, 'show_key', return_value=None), \
             patch.object(cli, 'run_json', return_value=launched), patch.object(cli, 'stop') as stop:
            life = self.make(FakeServer(), config(preset='Office'))
            life.connection()
            life.stop_if_ours()
        stop.assert_called_once_with('Office', None)
        self.assertEqual(life.state()['state'], 'stopped')
        self.assertFalse(life.state()['started_by_verna'])

    def test_failed_stop_keeps_ownership_for_a_retry(self):
        launched = {'ok': True, 'urls': ['http://127.0.0.1:8090'], 'reused': False}
        with patch.object(cli, 'running', return_value=[]), patch.object(cli, 'show_key', return_value=None), \
             patch.object(cli, 'run_json', return_value=launched), \
             patch.object(cli, 'stop', side_effect=[StrataError('Could not stop office: busy.'), None]) as stop:
            life = self.make(FakeServer(), config(preset='Office'))
            life.connection()
            with self.assertRaises(StrataError):
                life.stop_if_ours()
            self.assertTrue(life.state()['started_by_verna'])
            life.stop_if_ours()
        self.assertEqual(stop.call_count, 2)
        self.assertFalse(life.state()['started_by_verna'])

    def test_other_instance_running_refuses_to_start_a_second_model(self):
        rows = [{'name': 'big-model', 'state': 'ready', 'url': 'http://127.0.0.1:8080'}]
        with patch.object(cli, 'running', return_value=rows), patch.object(cli, 'run_json') as run:
            with self.assertRaises(StrataError) as caught:
                self.make(FakeServer(), config(preset='Office')).connection()
        run.assert_not_called()
        self.assertIn('big-model', str(caught.exception))

    def test_state_is_readable_while_starting(self):
        release = threading.Event()
        def slow_launch(args, timeout, configured=None):
            release.wait(10)
            return {'ok': True, 'urls': ['http://127.0.0.1:8090'], 'reused': False}
        with patch.object(cli, 'running', return_value=[]), patch.object(cli, 'show_key', return_value=None), \
             patch.object(cli, 'run_json', side_effect=slow_launch):
            life = self.make(FakeServer(), config(preset='Office'))
            worker = threading.Thread(target=life.connection, daemon=True)
            worker.start()
            seen, started = None, time.monotonic()
            while time.monotonic() - started < 3:
                before = time.monotonic()
                seen = life.state()['state']
                self.assertLess(time.monotonic() - before, .5)  # never blocked by the start
                if seen == 'starting':
                    break
                time.sleep(.05)
            self.assertEqual(seen, 'starting')
            self.assertFalse(life.current())
            release.set()
            worker.join(5)
        self.assertEqual(life.state()['state'], 'ready')

    def test_exit_during_start_stops_the_starting_preset(self):
        release = threading.Event()
        def slow_launch(args, timeout, configured=None):
            release.wait(10)
            return {'ok': True, 'urls': ['http://127.0.0.1:8090'], 'reused': False}
        with patch.object(cli, 'running', return_value=[]), patch.object(cli, 'show_key', return_value=None), \
             patch.object(cli, 'run_json', side_effect=slow_launch), patch.object(cli, 'stop') as stop:
            life = self.make(FakeServer(up=False), config(preset='Office'))
            worker = threading.Thread(target=lambda: self.assertRaises(Exception, life.connection), daemon=True)
            worker.start()
            for _ in range(60):
                if life.state()['state'] == 'starting':
                    break
                time.sleep(.05)
            life.stop_if_ours()
            release.set()
            worker.join(5)
        stop.assert_called_once_with('Office', None)

    def test_cancel_is_passed_to_cli_calls(self):
        rows = [{'name': 'office', 'state': 'ready', 'url': 'http://127.0.0.1:8080'}]
        check = lambda: None
        with patch.object(cli, 'running', return_value=rows) as running, \
             patch.object(cli, 'show_key', return_value=None) as show:
            self.make(FakeServer(), config(preset='Office')).connection(check=check)
        self.assertIs(running.call_args.kwargs.get('check'), check)
        self.assertIs(show.call_args.kwargs.get('check'), check)

    def test_cancel_during_start_stops_waiting(self):
        server = FakeServer(up=False)
        calls = []
        def check():
            calls.append(1)
            if len(calls) >= 2:
                raise TimeoutError('cancelled')
        release = threading.Event()
        def slow_launch(args, timeout, configured=None):
            release.wait(5)
            return {'ok': True, 'urls': ['http://127.0.0.1:8090'], 'reused': False}
        with patch.object(cli, 'running', return_value=[]), patch.object(cli, 'show_key', return_value=None), \
             patch.object(cli, 'run_json', side_effect=slow_launch):
            life = self.make(server, config(preset='Office'))
            with self.assertRaises(TimeoutError):
                life.connection(check=check)
            release.set()
            for thread in threading.enumerate():
                if thread.name == 'verna-strata-launch':
                    thread.join(5)
            # The launch finished after the cancel: Verna started it, so exit must stop it.
            self.assertTrue(life.state()['started_by_verna'])

    def test_failed_launch_reports_strata_message(self):
        with patch.object(cli, 'running', return_value=[]), \
             patch.object(cli, 'run_json', side_effect=StrataError('not enough memory')):
            life = self.make(FakeServer(), config(preset='Office'))
            with self.assertRaises(StrataError) as caught:
                life.connection()
        self.assertEqual(str(caught.exception), 'not enough memory')
        self.assertEqual(life.state()['state'], 'error')

    def test_401_rereads_key_once(self):
        server = FakeServer(key='new')
        rows = [{'name': 'office', 'state': 'ready', 'url': 'http://127.0.0.1:8080'}]
        with patch.object(cli, 'running', return_value=rows), \
             patch.object(cli, 'show_key', side_effect=['old', 'new']) as show:
            connection = self.make(server, config(preset='Office')).connection()
        self.assertEqual(connection['api_key'], 'new')
        self.assertEqual(show.call_count, 2)

    def test_second_401_raises(self):
        server = FakeServer(key='right')
        rows = [{'name': 'office', 'state': 'ready', 'url': 'http://127.0.0.1:8080'}]
        with patch.object(cli, 'running', return_value=rows), patch.object(cli, 'show_key', return_value='wrong'):
            with self.assertRaises(StrataError) as caught:
                self.make(server, config(preset='Office')).connection()
        self.assertIn('chave', str(caught.exception))

    def test_manual_url_must_be_loopback(self):
        with self.assertRaises(StrataError):
            self.make(FakeServer(), config(url='http://10.1.1.1:8080')).connection()
        connection = self.make(FakeServer(key='typed'), config(url='http://localhost:8080', api_key='typed')).connection()
        self.assertEqual(connection['api_key'], 'typed')
        self.assertFalse(connection['started_by_verna'])

    def test_connection_is_cached_until_invalidated(self):
        rows = [{'name': 'office', 'state': 'ready', 'url': 'http://127.0.0.1:8080'}]
        with patch.object(cli, 'running', return_value=rows) as running, patch.object(cli, 'show_key', return_value=None):
            life = self.make(FakeServer(), config(preset='Office'))
            life.connection(); life.connection()
            self.assertEqual(running.call_count, 1)
            life.invalidate(); life.connection()
            self.assertEqual(running.call_count, 2)


class FactoryTests(unittest.TestCase):
    def test_metadata_before_connection_uses_safe_defaults(self):
        from tools.strata_backend import factory
        with patch.object(factory, '_lifecycle', lifecycle.Lifecycle(config_reader=config('Office'))):
            info = factory.metadata()
        self.assertEqual(info['context'], 32768)
        self.assertEqual(info['thinking_values'], [False, True])
        self.assertEqual(info['provider'], 'strata')
        self.assertEqual(info['draft_tokens'], 0)

    def test_metadata_after_connection_reads_runtime(self):
        from tools.strata_backend import factory
        rows = [{'name': 'office', 'state': 'ready', 'url': 'http://127.0.0.1:8080'}]
        life = lifecycle.Lifecycle(config_reader=config('Office'), http_factory=FakeServer().http, sleep=lambda s: None)
        with patch.object(cli, 'running', return_value=rows), patch.object(cli, 'show_key', return_value=None):
            life.connection()
        with patch.object(factory, '_lifecycle', life):
            info = factory.metadata()
            self.assertTrue(factory.runtime_loaded())
        self.assertEqual(info['context'], 65536)
        self.assertEqual(info['model'], 'qwen-flash')

    def test_each_preset_keeps_its_own_remembered_runtime(self):
        from tools.strata_backend import factory
        levels = {'thinking_values': [False, 'low', 'medium', 'xhigh'], 'thinking_default': 'medium',
                  'server_alias': 'gyro'}
        factory._remember_runtime(lifecycle.Lifecycle(config_reader=config('Gyro 75K')), {**levels, 'context': 76800})
        factory._remember_runtime(lifecycle.Lifecycle(config_reader=config('Gyro 128K')), {**levels, 'context': 131072})
        factory._remembered.clear()  # read back from disk, as a new session would
        for preset, context in (('Gyro 75K', 76800), ('Gyro 128K', 131072)):
            with patch.object(factory, '_lifecycle', lifecycle.Lifecycle(config_reader=config(preset))):
                info = factory.metadata()
            self.assertEqual(info['context'], context)
            self.assertEqual(info['thinking_values'], [False, 'low', 'medium', 'xhigh'])

    def test_unseen_preset_borrows_thinking_levels_but_not_context(self):
        from tools.strata_backend import factory
        factory._remember_runtime(lifecycle.Lifecycle(config_reader=config('Gyro 75K')),
                                  {'thinking_values': [False, 'low', 'medium', 'xhigh'],
                                   'thinking_default': 'medium', 'server_alias': 'gyro', 'context': 76800})
        with patch.object(factory, '_lifecycle', lifecycle.Lifecycle(config_reader=config('Gyro 128K'))):
            info = factory.metadata()
        self.assertEqual(info['thinking_values'], [False, 'low', 'medium', 'xhigh'])
        self.assertEqual(info['thinking_default'], 'medium')
        self.assertEqual(info['context'], 32768)
        self.assertEqual(info['model'], '')

    def test_a_model_defaulting_to_its_deepest_level_starts_at_a_moderate_one(self):
        from App.verna_core import VernaCore, opcoes_nivel_thinking
        from tools.inference_support import default_thinking
        info = {'thinking_values': [False, 'low', 'high', 'xhigh'], 'thinking_default': 'xhigh', 'context': 262144}
        with patch('tools.inference_backend.metadata', return_value=info):
            options = opcoes_nivel_thinking()
            self.assertEqual(next(o['value'] for o in options if o['default']), 'alto')
            self.assertEqual(VernaCore(None, persistir=False)._opcoes_thinking(), ('high', 262144))
            chosen = VernaCore(None, persistir=False, nivel_thinking='muito_alto')
            self.assertEqual(chosen._opcoes_thinking(), ('xhigh', 262144))  # a picked level still wins
        self.assertEqual(default_thinking([False, 'low', 'medium', 'high', 'xhigh'], 'xhigh'), 'medium')
        self.assertEqual(default_thinking([False, True], True), True)

    def test_single_entry_file_from_older_versions_is_still_read(self):
        from tools.strata_backend import factory
        factory._remembered_path().write_text(json.dumps(
            {'context': 76800, 'thinking_values': [False, 'medium'], 'thinking_default': 'medium',
             'server_alias': 'gyro', 'preset': 'Gyro 75K'}), encoding='utf-8')
        with patch.object(factory, '_lifecycle', lifecycle.Lifecycle(config_reader=config('Gyro 75K'))):
            self.assertEqual(factory.metadata()['context'], 76800)

    def test_metadata_uses_the_saved_output_budget(self):
        from tools.strata_backend import factory
        from tools.llamacpp_backend import factory as llama
        life = lifecycle.Lifecycle(config_reader=config('Office'))
        with patch.object(factory, '_lifecycle', life), \
                patch.object(llama, 'configuration', return_value={'generation': {'num_predict': 8192}}):
            self.assertEqual(factory.metadata()['generation']['num_predict'], 8192)
        with patch.object(factory, '_lifecycle', life), \
                patch.object(llama, 'configuration', side_effect=OSError('broken')):
            self.assertEqual(factory.metadata()['generation']['num_predict'], 32768)


class CliErrorShapeTests(unittest.TestCase):
    def test_structured_error_uses_its_message(self):
        import subprocess
        result = subprocess.CompletedProcess([], 1, '{"ok": false, "error": {"code": "x", "message": "No preset named Foo"}}', '')
        with patch.object(cli, 'command', return_value=(['strata'], {})), patch.object(cli, '_execute', return_value=result):
            with self.assertRaises(StrataError) as caught:
                cli.run_json(['launch'], 5)
        self.assertEqual(str(caught.exception), 'No preset named Foo')


if __name__ == '__main__':
    unittest.main()


class ManagedClientTests(unittest.TestCase):
    ROWS = [{'name': 'office', 'state': 'ready', 'url': 'http://127.0.0.1:8080'}]

    def run_chat(self, chat_handler, keys, think=None, server=None):
        from tools.strata_backend import factory
        server = server or FakeServer()
        posted = []
        def handler(request):
            if request.url.path == '/v1/chat/completions':
                posted.append((json.loads(request.content), request.headers.get('authorization')))
                return chat_handler(len(posted))
            return server.handler(request)
        transport = httpx.MockTransport(handler)
        life = lifecycle.Lifecycle(config_reader=config('Office'), sleep=lambda s: None,
                                   http_factory=lambda: httpx.Client(transport=transport))
        real_init = factory.StrataClient.__init__
        def init(client, *args, **kwargs):
            real_init(client, *args, **kwargs)
            client._client._transport = transport
        with patch.object(cli, 'running', return_value=self.ROWS), patch.object(cli, 'show_key', side_effect=keys), \
             patch.object(factory.StrataClient, '__init__', init):
            client = factory.StrataManagedClient(life, timeout=5)
            result = client.chat(model='verna', messages=[{'role': 'user', 'content': 'oi'}],
                                 options={'num_ctx': 32768, 'draft_num_predict': 3, 'num_predict': 100},
                                 **({} if think is None else {'think': think}))
        return result, posted

    def test_chat_uses_preset_context_and_server_alias(self):
        ok = lambda n: httpx.Response(200, json={'choices': [{'message': {'content': 'olá'}, 'finish_reason': 'stop'}]})
        result, posted = self.run_chat(ok, [None])
        self.assertEqual(result.message.content, 'olá')
        self.assertEqual(posted[0][0]['model'], 'qwen-flash')
        self.assertEqual(posted[0][0]['max_tokens'], 100)

    def test_chat_401_reconnects_with_fresh_key_once(self):
        def chat(n):
            if n == 1:
                return httpx.Response(401, json={'error': {'message': 'missing or wrong API key'}})
            return httpx.Response(200, json={'choices': [{'message': {'content': 'ok'}, 'finish_reason': 'stop'}]})
        result, posted = self.run_chat(chat, ['old', 'new'])
        self.assertEqual(result.message.content, 'ok')
        self.assertEqual([auth for _, auth in posted], ['Bearer old', 'Bearer new'])


class ThinkingAndBusyTests(unittest.TestCase):
    def test_think_is_clamped_to_what_the_model_accepts(self):
        # Before the first connection metadata guesses [False, True]; a preset without thinking must still answer.
        server = FakeServer()
        plain = {**PROPS, 'chat_template': '{{ messages }}'}
        original = server.handler
        server.handler = lambda request: httpx.Response(200, json=plain) if request.url.path == '/props' else original(request)
        ok = lambda n: httpx.Response(200, json={'choices': [{'message': {'content': 'ok'}, 'finish_reason': 'stop'}]})
        result, posted = ManagedClientTests.run_chat(ManagedClientTests(), ok, [None], think=True, server=server)
        self.assertEqual(result.message.content, 'ok')
        self.assertNotIn('chat_template_kwargs', posted[0][0])

    def test_busy_while_a_client_is_connecting(self):
        from tools.strata_backend import factory
        life = lifecycle.Lifecycle(config_reader=config('Office'))
        with patch.object(factory, '_lifecycle', life):
            self.assertFalse(factory.busy())
            life._connecting.set()
            try:
                self.assertTrue(factory.busy())
            finally:
                life._connecting.clear()

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())
