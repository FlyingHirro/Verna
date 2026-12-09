"""Desktop runs the loopback host and yields the model to a terminal-owned engine.

Temp databases and registration only; never touches the user's data, model or window.
"""
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from App import local_host
from App.local_host import LocalHost, read_registration
from tools import conversation_store as chats, workspace_store as store, action_log

NOTICE = 'Um terminal da Verna está usando o modelo. Feche-o ou continue por lá.'


class TempData(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.registration = self.root / 'cli-host.json'
        for p in (patch.object(chats, 'DB_PATH', str(self.root / 'chats.db')),
                  patch.object(store, 'DB_PATH', self.root / 'workspace.db'),
                  patch.object(action_log, 'DB_PATH', self.root / 'actions.db'),
                  patch.object(local_host, 'REGISTRATION', self.registration)):
            p.start()
            self.addCleanup(p.stop)

    def write_cli_registration(self, pid=None):
        self.registration.write_text(json.dumps({'pid': pid or os.getppid(), 'port': 1, 'token': 't', 'owner': 'cli',
                                                 'instance': 'terminal', 'started': time.time()}), encoding='utf-8')


import importlib.util

_HAS_WEBVIEW = importlib.util.find_spec('webview') is not None

class DesktopHostTests(TempData):
    def make_api(self):
        with patch('App.workspace_features.VoiceService'):
            from App.verna_ui_bridge import Api
            api = Api()
        api._runtime_services = Mock()
        api._reminder_scheduler = Mock()
        api._start_workspace = Mock()
        api._stop_workspace = Mock()
        return api

    def start(self, api):
        with patch('tools.desktop_control.on_panic'):
            api.start_services()
        self.addCleanup(api.stop_services)

    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_start_services_starts_and_registers_host(self):
        api = self.make_api()
        self.start(api)
        host = api._local_host
        self.assertEqual(host.owner, 'desktop')
        self.assertIsNotNone(host.server)
        saved = read_registration(self.registration)
        self.assertEqual((saved['owner'], saved['instance'], saved['port']), ('desktop', host.instance, host.port))
        health = requests.get(f'http://127.0.0.1:{host.port}/v1/health',
                              headers={'Authorization': 'Bearer ' + host.token}, timeout=5)
        self.assertEqual(health.json()['owner'], 'desktop')
        api.stop_services()
        self.assertIsNone(host.server)
        self.assertFalse(self.registration.exists())
        self.assertFalse(api._host_retry.is_alive())

    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_desktop_does_not_load_when_cli_host_live(self):
        self.write_cli_registration()
        api = self.make_api()
        self.start(api)
        self.assertEqual(api._cli_owner_notice(), NOTICE)
        self.assertEqual(read_registration(self.registration)['owner'], 'cli')  # Never overwritten.
        cid = chats.criar_conversa('x')
        with patch('App.engine.VernaCore') as core:
            self.assertEqual(api._run_desktop_task(cid, 'hello', [], False, False), NOTICE)
            core.assert_not_called()
        self.assertEqual(store.listing('task'), [])
        self.assertEqual(api._cores, {})
        with patch('tools.llamacpp_backend.factory.select_model') as select:
            self.assertEqual(api.selecionar_modelo('C:/models/x.gguf'), {'ok': False, 'error': NOTICE})
            select.assert_not_called()
        with patch('tools.llamacpp_backend.factory.update_settings', return_value={}) as update:
            self.assertEqual(api.salvar_configuracao_modelo({'model': 'C:/models/x.gguf', 'load': True}),
                             {'ok': False, 'error': NOTICE})
            self.assertEqual(api.salvar_configuracao_modelo({'model': 'C:/models/x.gguf'}),
                             {'ok': False, 'error': NOTICE})
            update.assert_not_called()
            self.assertTrue(api.salvar_configuracao_modelo({'model': 'C:/models/x.gguf', 'load': False})['ok'])
            update.assert_called_once()

    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_backend_switch_and_strata_update_refused_while_cli_owner_live(self):
        from tools import backend_updates as updates
        self.write_cli_registration()
        api = self.make_api()
        with patch('tools.inference_backend.switch') as switch, patch.object(updates.JOBS, 'start') as start:
            self.assertEqual(api.definir_backend('strata', 'Qwen'), {'ok': False, 'error': NOTICE})
            self.assertEqual(api.definir_backend('llamacpp'), {'ok': False, 'error': NOTICE})
            self.assertEqual(api.iniciar_atualizacao('strata'), {'ok': False, 'error': NOTICE})
            switch.assert_not_called()
            start.assert_not_called()
            # A llama.cpp update only swaps the executable (load=False): still allowed.
            start.return_value = {'ok': True, 'kind': 'llamacpp'}
            self.assertTrue(api.iniciar_atualizacao('llamacpp')['ok'])
            start.assert_called_once()

    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_backend_switch_allowed_without_cli_owner(self):
        api = self.make_api()
        with patch('tools.inference_backend.switch', return_value={'backend': 'strata', 'preset': 'Qwen'}) as switch:
            self.assertEqual(api.definir_backend('strata', 'Qwen'), {'ok': True, 'backend': 'strata', 'preset': 'Qwen'})
        switch.assert_called_once_with('strata', 'Qwen')

    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_terminal_tasks_hosted_by_desktop_are_not_blocked(self):
        self.write_cli_registration()
        api = self.make_api()
        cid = chats.criar_conversa('x')
        with patch('App.workspace_features.WorkspaceFeatures._run_desktop_task', return_value='ran') as run:
            self.assertEqual(api._run_desktop_task(cid, 'hi', channel=Mock(), origin='cli'), 'ran')
            run.assert_called_once()
            self.assertEqual(api._run_desktop_task(cid, 'hi'), NOTICE)
            run.assert_called_once()

    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_no_notice_without_cli_owner(self):
        api = self.make_api()
        self.assertIsNone(api._cli_owner_notice())
        self.write_cli_registration(pid=os.getpid())  # Own pid never counts as a terminal owner.
        self.assertIsNone(api._cli_owner_notice())
        self.registration.write_text(json.dumps({'pid': os.getppid(), 'owner': 'desktop', 'started': time.time()}), encoding='utf-8')
        self.assertIsNone(api._cli_owner_notice())

    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_desktop_takes_over_registration_after_cli_exits(self):
        self.write_cli_registration()
        api = self.make_api()
        self.start(api)
        self.assertEqual(read_registration(self.registration)['owner'], 'cli')
        self.registration.unlink()
        end = time.monotonic() + 4
        saved = None
        while time.monotonic() < end:
            saved = read_registration(self.registration)
            if saved:
                break
            time.sleep(0.05)
        self.assertIsNotNone(saved)
        self.assertEqual((saved['owner'], saved['instance']), ('desktop', api._local_host.instance))
        self.assertIsNone(api._cli_owner_notice())

    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_resume_refused_while_cli_owner_live(self):
        self.write_cli_registration()
        api = self.make_api()
        cid = chats.criar_conversa('x')
        task = store.save('task', {'conversation_id': cid, 'objective': 'do it', 'status': 'interrupted', 'events': []})
        with patch('App.workspace_features.WorkspaceFeatures._run_desktop_task') as run:
            result = api.workspace('task_resume', {'id': task['id']})
        self.assertFalse(result['ok'])
        self.assertIn(NOTICE, result['error'])
        self.assertEqual(store.get('task', task['id'])['status'], 'interrupted')
        self.assertNotIn('resume_from_status', store.get('task', task['id']))
        run.assert_not_called()

    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_routine_marked_missed_not_consumed_while_cli_owner_live(self):
        self.write_cli_registration()
        api = self.make_api()
        due = time.time() - 60
        routine = store.save('routine', {'name': 'Once', 'prompt': 'hi', 'schedule': 'once', 'enabled': True,
                                         'next_due': due, 'running': False, 'missed': False})
        with patch('App.workspace_features.WorkspaceFeatures._run_desktop_task') as run:
            with self.assertRaisesRegex(ValueError, 'terminal'):  # The routine loop logs it once; next ticks skip it.
                api._routine_tick()
            result = api.workspace('routine_run', {'id': routine['id']})
        run.assert_not_called()
        self.assertFalse(result['ok'])
        self.assertIn(NOTICE, result['error'])
        saved = store.get('routine', routine['id'])
        self.assertEqual((saved['enabled'], saved['next_due'], saved['missed'], saved['running']), (True, due, True, False))
        self.assertNotIn('last_run', saved)
        self.assertEqual(chats.listar_conversas(), [])

    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_retry_thread_starts_even_if_first_register_fails(self):
        api = self.make_api()
        with patch.object(api._local_host, 'register', side_effect=[PermissionError('busy')] + [True] * 1000) as register, \
                patch('App.verna_ui_bridge.HOST_RETRY_SECONDS', 0.05):
            self.start(api)
            self.assertTrue(api._host_retry.is_alive())
            end = time.monotonic() + 3
            while register.call_count < 2 and time.monotonic() < end:
                time.sleep(0.02)
            self.assertGreaterEqual(register.call_count, 2)

    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_retry_failure_logged_once_per_distinct_failure(self):
        api = self.make_api()
        failures = [PermissionError('busy')] * 5 + [OSError('disk')] * 3
        with patch.object(api._local_host, 'register', side_effect=failures + [True] * 100) as register, \
                patch('App.verna_ui_bridge.HOST_RETRY_SECONDS', 0.02), patch('builtins.print') as log:
            self.start(api)
            end = time.monotonic() + 3
            while register.call_count < len(failures) + 1 and time.monotonic() < end:
                time.sleep(0.02)
            api.stop_services()
        lines = [c.args[0] for c in log.call_args_list if '[cli host]' in str(c.args[0])]
        self.assertEqual(len(lines), 2, lines)

    def test_recover_skips_action_recovery_when_cli_host_live(self):
        from App import ui_session
        self.write_cli_registration()
        with patch.object(ui_session.action_log, 'recover_interrupted', return_value=[{'id': 1}]) as recover:
            self.assertEqual(ui_session.recover()['unconfirmed_actions'], [])
            recover.assert_not_called()
            self.registration.unlink()
            self.assertEqual(ui_session.recover()['unconfirmed_actions'], [{'id': 1}])
            recover.assert_called_once()


class FakeCore:
    """Emits one text delta, asks one approval, completes."""

    def __init__(self, conversation_id=None, mensagens_iniciais=None, **kwargs):
        self.conversation_id = conversation_id
        self._confirm = kwargs.get('confirm')
        self._interact = kwargs.get('interact')
        self._on_texto = kwargs.get('on_texto')
        self._cancelar_autonomo = threading.Event()
        self._turn_outcome = {'status': 'completed'}
        self._session_folder = None
        self.decision = None

    def definir_nivel_thinking(self, level):
        pass

    def cancelar_modo_autonomo(self):
        self._cancelar_autonomo.set()

    def enviar_mensagem(self, text, anexos=None, pesquisa_profunda=False, **kwargs):
        self._on_texto({'conversation_id': self.conversation_id, 'kind': 'delta', 'text': 'Hello from the engine'})
        self.decision = self._confirm('write_file', {'path': 'x'})
        self._turn_outcome = {'status': 'completed', 'decision': str(self.decision)}
        return 'ok'

    enviar_mensagem_autonoma = enviar_mensagem


class RealEngineHostTests(TempData):
    def test_host_with_real_engine_routes_turn_and_events(self):
        from tests.test_local_host import Stream
        with patch('App.engine.VernaCore', FakeCore):
            from App.engine import VernaEngine
            engine = VernaEngine(headless=True)
            host = LocalHost(engine, 'cli', self.registration)
            info = host.start()
            self.addCleanup(host.stop)
            url, token = f'http://127.0.0.1:{info["port"]}', info['token']
            auth = {'Authorization': 'Bearer ' + token}
            folder = self.root / 'proj'
            folder.mkdir()
            client = requests.post(url + '/v1/session', json={'folder': str(folder)}, headers=auth, timeout=10).json()
            stream = Stream(url, token, client['client_id'])
            try:
                reply = requests.post(url + '/v1/message', json={
                    'client_id': client['client_id'], 'text': 'hello', 'attachments': [], 'autonomous': False,
                    'deep': False, 'thinking': None, 'permission': 'ask'}, headers=auth, timeout=10)
                self.assertEqual(reply.status_code, 202, reply.text)
                text = stream.next('text', timeout=10)['data']
                self.assertEqual(text['text'], 'Hello from the engine')
                confirm = stream.next('confirm', timeout=10)['data']
                self.assertEqual((confirm['name'], confirm['args']), ('write_file', {'path': 'x'}))
                answer = requests.post(url + '/v1/confirm', json={'client_id': client['client_id'], 'id': confirm['id'],
                                                                  'answer': 'yes'}, headers=auth, timeout=10)
                self.assertEqual(answer.status_code, 200, answer.text)
                finished = stream.next('finished', timeout=10)['data']
                self.assertEqual((finished['status'], finished['result']), ('completed', 'ok'))
                self.assertIs(engine._cores[finished['conversation_id']].decision, True)
                task = store.listing('task')[0]
                self.assertEqual((task['status'], task['origin']), ('completed', 'cli'))
            finally:
                host.stop()
                stream.close()

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
