"""Real HTTP transport; fake generation. Never touches the user's databases/model."""
import concurrent.futures
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from App.mobile_server import MobileServer
from App import tailscale_connection
from tools import conversation_store as chats, workspace_store as store


import importlib.util

_HAS_WEBVIEW = importlib.util.find_spec('webview') is not None

class MobileServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.patchers = [patch.object(chats, 'DB_PATH', str(root / 'chats.db')),
                         patch.object(store, 'DB_PATH', root / 'workspace.db'),
                         patch.object(tailscale_connection, 'local_ipv4', return_value=None)]
        for p in self.patchers:
            p.start()
            self.addCleanup(p.stop)
        self.api = Mock()
        self.api.conversation_id_ativa = 999
        self.api._run_desktop_task.return_value = 'Resposta simulada'
        self.api.listar_modelos.return_value = {'models': [{'path': 'C:/models/known.gguf'}]}
        self.api.selecionar_modelo.return_value = {'ok': True}
        self.api.responder_confirmacao.return_value = True
        self.api.responder_menu.return_value = True
        self.api.cancelar_modo_autonomo.return_value = True
        self.server = MobileServer(self.api, root / 'mobile.json')
        self.server.start('127.0.0.1', 0)
        self.addCleanup(self.server.stop)
        self.url = f'http://127.0.0.1:{self.server.server.server_address[1]}'
        self.cid = chats.criar_conversa('Teste Android')

    def http(self, path='/v1/state', data=None, headers=None):
        return requests.request('GET' if data is None else 'POST', self.url + path,
                                json=data, headers=headers if headers is not None else
                                {'Authorization': 'Bearer ' + self.server.token}, timeout=25)

    def test_default_start_binds_loopback_only(self):
        other = MobileServer(self.api, Path(self.temp.name) / 'other.json')
        other.start(port=0)
        self.addCleanup(other.stop)
        self.assertEqual(other.server.server_address[0], '127.0.0.1')

    def message(self, **extra):
        return {'conversation_id': self.cid, 'text': 'Olá', 'request_id': 'request-test-001', **extra}

    def test_no_access_without_token_or_with_browser_origin(self):
        self.assertEqual(self.http(headers={}).status_code, 401)
        self.assertEqual(self.http(headers={'Authorization': 'Bearer wrong'}).status_code, 401)
        self.assertEqual(self.http(headers={'Authorization': 'Bearer ' + self.server.token,
                                            'Origin': 'http://untrusted.test'}).status_code, 401)
        response = self.http()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertNotIn('Access-Control-Allow-Origin', response.headers)

    def test_tailscale_start_requires_a_connected_pc(self):
        self.server.stop()
        with self.assertRaisesRegex(ValueError, 'Conecte o Tailscale'):
            self.server.start_tailscale(port=0)
        self.assertIsNone(self.server.server)

    def test_tailscale_mode_binds_only_the_detected_address_and_keeps_pairing(self):
        original_token = self.server.token
        with self.assertRaisesRegex(ValueError, 'Desative o acesso atual'):
            self.server.start_tailscale(port=0)
        self.server.stop()
        with patch.object(tailscale_connection, 'local_ipv4', return_value='127.0.0.2'):
            status = self.server.start_tailscale(port=0)
        host, port = self.server.server.server_address
        self.assertEqual(host, '127.0.0.2')
        self.url = f'http://{host}:{port}'
        self.assertEqual(status['urls'], [self.url])
        self.assertEqual(status['tailscale_address'], host)
        self.assertEqual(status['token'], original_token)
        with requests.Session() as client:
            client.trust_env = False
            response = client.get(self.url + '/v1/state', timeout=5,
                                  headers={'Authorization': 'Bearer ' + original_token})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(client.get(self.url + '/v1/state', timeout=5).status_code, 401)

    def test_state_does_not_expose_pairing_key_or_internal_request_text(self):
        self.server.requests['x'] = {'_text': 'private retry data', 'status': 'running'}
        data = self.http().json()
        self.assertEqual(data['protocol'], 1)
        self.assertEqual(data['conversations'][0]['id'], self.cid)
        self.assertNotIn(self.server.token, json.dumps(data))
        self.assertNotIn('_text', json.dumps(data))

    def test_explicit_conversation_and_no_desktop_navigation(self):
        self.assertIn(self.http('/v1/messages', self.message()).status_code, (200, 202))
        for _ in range(100):
            if self.server.requests['request-test-001']['status'] == 'finished':
                break
            time.sleep(.01)
        self.api._run_desktop_task.assert_called_once_with(self.cid, 'Olá', [], False, False,
                                                          ui_request_id='request-test-001', origin='mobile')
        self.assertEqual(self.api.conversation_id_ativa, 999)

    def test_idempotency_and_conflicting_retry(self):
        self.http('/v1/messages', self.message())
        self.http('/v1/messages', self.message())
        self.assertEqual(self.http('/v1/messages', self.message(text='Outra mensagem')).status_code, 400)
        self.assertEqual(self.api._run_desktop_task.call_count, 1)

    def test_parallel_mobile_requests_are_rejected_until_completion(self):
        entered, release = threading.Event(), threading.Event()
        def generation(*args, **kwargs):
            entered.set()
            release.wait(2)
            return 'Final'
        self.api._run_desktop_task.side_effect = generation
        try:
            self.assertEqual(self.http('/v1/messages', self.message()).status_code, 202)
            self.assertTrue(entered.wait(1))
            self.assertEqual(self.http('/v1/messages', self.message(request_id='second-request')).status_code, 409)
        finally:
            release.set()

    def test_invalid_messages_do_not_start_inference(self):
        for extra in ({'text': ''}, {'text': 'x' * 60001}, {'conversation_id': 987654},
                      {'conversation_id': True}, {'request_id': 'x'}, {'autonomous': 'true'}):
            with self.subTest(extra=list(extra)):
                self.assertEqual(self.http('/v1/messages', self.message(**extra)).status_code, 400)
        self.api._run_desktop_task.assert_not_called()

    def test_history_pagination(self):
        for i in range(85):
            chats.adicionar_mensagem(self.cid, 'user', f'Mensagem {i}')
        latest = self.http(f'/v1/history?conversation_id={self.cid}').json()
        self.assertEqual(latest['offset'], 5)
        self.assertTrue(latest['has_more'])
        first = self.http(f'/v1/history?conversation_id={self.cid}&offset=0').json()
        self.assertEqual(first['items'][0]['content'], 'Mensagem 0')

    def test_live_answer_and_pending_approval_survive_reconnection(self):
        self.server.publish('text', {'conversation_id': self.cid, 'kind': 'delta', 'text': 'Olá '})
        self.server.publish('text', {'conversation_id': self.cid, 'kind': 'delta', 'text': 'Android'})
        self.server.publish('thought', {'conversation_id': self.cid, 'text': 'Pensamento simulado'})
        self.server.publish('confirm', {'id': 3, 'nome': 'write_file', 'args': {'path': 'demo'}})
        state = self.http().json()
        self.assertEqual(state['live'][str(self.cid)]['text'], 'Olá Android')
        self.assertEqual(state['pending']['confirm']['id'], 3)
        self.server.publish('confirm_closed', 3)
        self.server.publish('task', {'conversation_id': self.cid, 'status': 'completed'})
        state = self.http().json()
        self.assertFalse(state['pending'])
        self.assertNotIn(str(self.cid), state['live'])

    def test_stream_reset_discards_rejected_partial(self):
        self.server.publish('text', {'conversation_id': self.cid, 'kind': 'delta', 'text': 'Inválido'})
        self.server.publish('text', {'conversation_id': self.cid, 'kind': 'reset'})
        self.server.publish('text', {'conversation_id': self.cid, 'kind': 'delta', 'text': 'Correto'})
        self.assertEqual(self.http().json()['live'][str(self.cid)]['text'], 'Correto')

    def test_stream_keep_survives_the_next_rounds_reset(self):
        for event in ({'kind': 'delta', 'text': 'Resposta completa'}, {'kind': 'keep'}, {'kind': 'reset'},
                      {'kind': 'delta', 'text': 'Rascunho'}, {'kind': 'reset'}, {'kind': 'delta', 'text': 'Final'}):
            self.server.publish('text', {'conversation_id': self.cid, **event})
        live = self.http().json()['live'][str(self.cid)]
        self.assertEqual((live['kept'], live['text']), ('Resposta completa\n\n', 'Final'))

    def test_long_poll_wakes_on_new_event(self):
        with concurrent.futures.ThreadPoolExecutor() as pool:
            future = pool.submit(self.http, '/v1/events?after=0')
            time.sleep(.05)
            self.server.publish('tool', {'name': 'file_ops'})
            result = future.result(2)
        self.assertEqual(result.json()['events'][0]['kind'], 'tool')

    def test_alerts_long_poll_holds_until_an_approval_arrives(self):
        rows = {'approvals': [], 'tasks': [], 'reminders': []}
        with patch.object(self.server.features, 'alert_rows', side_effect=lambda: json.loads(json.dumps(rows))):
            first = self.http('/v2/alerts').json()
            self.assertRegex(first['digest'], r'^[a-f0-9]{32}$')
            with concurrent.futures.ThreadPoolExecutor() as pool:
                started = time.monotonic()
                future = pool.submit(self.http, '/v2/alerts?wait=' + first['digest'])
                time.sleep(.2)
                self.assertFalse(future.done())
                rows['approvals'] = [{'kind': 'confirm', 'id': '7'}]
                with self.server.condition:
                    self.server.condition.notify_all()
                changed = future.result(2).json()
            self.assertLess(time.monotonic() - started, 2)
            self.assertEqual(changed['approvals'][0]['id'], '7')
            self.assertNotEqual(changed['digest'], first['digest'])
            # A stale digest answers at once; a malformed one is refused.
            self.assertEqual(self.http('/v2/alerts?wait=' + first['digest']).json()['digest'], changed['digest'])
            self.assertEqual(self.http('/v2/alerts?wait=nope').status_code, 400)

    def test_alerts_long_poll_ends_when_the_key_rotates(self):
        rows = {'approvals': [], 'tasks': [], 'reminders': []}
        with patch.object(self.server.features, 'alert_rows', return_value=rows):
            digest = self.http('/v2/alerts').json()['digest']
            with concurrent.futures.ThreadPoolExecutor() as pool:
                future = pool.submit(self.http, '/v2/alerts?wait=' + digest)
                time.sleep(.2)
                self.server.rotate()
                self.assertEqual(future.result(2).status_code, 401)

    def test_rotating_token_revokes_existing_and_waiting_requests(self):
        old = {'Authorization': 'Bearer ' + self.server.token}
        with concurrent.futures.ThreadPoolExecutor() as pool:
            future = pool.submit(self.http, '/v1/events?after=0', None, old)
            time.sleep(.1)
            self.server.rotate()
            self.assertEqual(future.result(2).status_code, 401)
        self.assertEqual(self.http(headers=old).status_code, 401)
        self.assertEqual(self.http().status_code, 200)

    def test_event_overflow_requires_snapshot_recovery(self):
        for i in range(2050):
            self.server.publish('test', i)
        data = self.http('/v1/events?after=0').json()
        self.assertTrue(data['reset'])
        self.assertEqual(len(data['events']), 2048)

    def test_new_chat_does_not_change_desktop_selection(self):
        response = self.http('/v1/conversations', {'title': 'No celular'})
        self.assertEqual(response.status_code, 201)
        self.assertTrue(chats.conversa_existe(response.json()['id']))
        self.assertEqual(self.api.conversation_id_ativa, 999)

    def test_only_known_models_are_selectable_and_no_rpc_dispatch(self):
        self.assertEqual(self.http('/v1/model', {'path': 'C:/secret.gguf'}).status_code, 400)
        self.assertEqual(self.http('/v1/model', {'path': 'C:/models/known.gguf'}).status_code, 200)
        self.api.selecionar_modelo.assert_called_once_with('C:/models/known.gguf')
        self.assertEqual(self.http('/v1/controle_celular', {'action': 'rotate'}).status_code, 404)

    def test_approval_is_typed_and_stale_approval_is_rejected(self):
        self.assertEqual(self.http('/v1/confirm', {'id': 2, 'accepted': 'false'}).status_code, 400)
        self.api.responder_confirmacao.assert_not_called()
        self.assertEqual(self.http('/v1/confirm', {'id': 2, 'accepted': False}).status_code, 200)
        self.api.responder_confirmacao.assert_called_once_with(2, False)
        self.api.responder_confirmacao.return_value = False
        self.assertEqual(self.http('/v1/confirm', {'id': 2, 'accepted': True}).status_code, 409)

    def test_cancel_targets_the_requested_conversation(self):
        self.assertEqual(self.http('/v1/cancel', {'conversation_id': self.cid}).status_code, 200)
        self.api.cancelar_modo_autonomo.assert_called_once_with(self.cid)

    def test_oversize_request_rejected_without_parsing(self):
        response = requests.post(self.url + '/v1/messages', json={'text': 'x' * 140000},
                                 headers={'Authorization': 'Bearer ' + self.server.token}, timeout=3)
        self.assertEqual(response.status_code, 413)
        self.api._run_desktop_task.assert_not_called()

    def test_stop_closes_listener_without_cancelling_desktop_work(self):
        self.server.stop()
        self.assertFalse(self.server.status()['enabled'])
        self.api.cancelar_modo_autonomo.assert_not_called()

    def test_request_id_survives_server_recreation_without_replaying(self):
        self.http('/v1/messages', self.message())
        for _ in range(200):
            saved = store.get('setting', 'mobile-request:request-test-001')
            if saved and saved['request']['status'] == 'finished':
                break
            time.sleep(.01)
        self.server.stop()
        replacement = MobileServer(self.api, self.server.path)
        replacement.start('127.0.0.1', 0)
        self.addCleanup(replacement.stop)
        self.server = replacement
        self.url = f'http://127.0.0.1:{replacement.server.server_address[1]}'
        self.assertEqual(self.http('/v1/messages', self.message()).status_code, 200)
        self.assertEqual(self.api._run_desktop_task.call_count, 1)

    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_real_desktop_task_and_confirmation_path_with_simulated_inference(self):
        from App.verna_ui_bridge import Api
        api = Api()
        api.set_window(Mock())
        api.conversation_id_ativa = 999
        api._mobile = self.server
        self.server.api = api
        core = api._obter_core(self.cid)
        self.addCleanup(api._voice.close)
        def simulated_generation(text, **kwargs):
            chats.adicionar_mensagem(self.cid, 'user', text)
            core._on_tool_start('example', {'read_only': True})
            approved = core._confirm('example', {'description': 'Simulated action; no effects'})
            core._on_tool_result('example', 'Approved' if approved else 'Denied')
            answer = 'Confirmada pelo Android' if approved else 'Cancelada pelo Android'
            api._on_texto({'conversation_id': self.cid, 'kind': 'delta', 'text': answer})
            chats.adicionar_mensagem(self.cid, 'assistant', answer)
            core._turn_outcome = {'status': 'completed'}
            return answer
        with patch.object(core, 'enviar_mensagem', side_effect=simulated_generation):
            response = self.http('/v1/messages', self.message())
            self.assertEqual(response.status_code, 202)
            pending = None
            for _ in range(200):
                pending = self.http().json()['pending'].get('confirm')
                if pending:
                    break
                time.sleep(.01)
            self.assertIsNotNone(pending)
            self.assertEqual(pending['conversation_id'], self.cid)
            self.assertEqual(self.http('/v1/confirm', {'id': pending['id'], 'accepted': True}).status_code, 200)
            for _ in range(200):
                if self.server.requests['request-test-001']['status'] == 'finished':
                    break
                time.sleep(.01)
        self.assertEqual(chats.obter_mensagens(self.cid)[-1]['content'], 'Confirmada pelo Android')
        self.assertEqual(store.listing('task')[0]['status'], 'completed')
        self.assertEqual(api.conversation_id_ativa, 999)
        self.assertFalse(self.http().json()['pending'])

    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_rich_turn_reaches_the_pc_core_and_reconciles_after_restart(self):
        from App.verna_ui_bridge import Api
        api = Api()
        api.set_window(Mock())
        api.conversation_id_ativa = 999
        api._mobile = self.server
        self.server.api = api
        core = api._obter_core(self.cid)
        self.addCleanup(api._voice.close)
        level = next(opt['value'] for opt in api.obter_opcoes_nivel_thinking())
        contents = 'Arquivo incluído pelo Android'.encode('utf-8')
        file_id = 'a' * 32
        response = requests.post(self.url + '/v2/upload', params={'cid': self.cid, 'id': file_id, 'name': 'Texto do telefone.txt'},
                                 data=contents, headers={'Authorization': 'Bearer ' + self.server.token}, timeout=5)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json()['kind'], 'text')
        self.assertNotIn('path', response.json())
        observed = []

        def simulate(text, anexos, pesquisa_profunda):
            observed.append((text, Path(anexos[0]).read_bytes(), pesquisa_profunda, core.nivel_thinking, core.conversation_id))
            chats.adicionar_mensagem(self.cid, 'user', text, attachments=anexos)
            chats.adicionar_mensagem(self.cid, 'assistant', 'Resultado')
            return 'Resultado'

        payload = self.message(text='', attachment_ids=[file_id], deep=True, thinking=level)
        with patch.object(core, 'enviar_mensagem', side_effect=simulate):
            response = self.http('/v2/messages', payload)
            self.assertEqual(response.status_code, 202, response.text)
            for _ in range(100):
                record = self.http('/v2/request', {'request_id': payload['request_id']}).json()['record']
                if record['status'] == 'finished':
                    break
                time.sleep(.01)
            self.server.stop()
            replacement = MobileServer(api, self.server.path)
            replacement.start('127.0.0.1', 0)
            self.addCleanup(replacement.stop)
            api._mobile = self.server = replacement
            self.url = f'http://127.0.0.1:{replacement.server.server_address[1]}'
            self.assertEqual(self.http('/v2/messages', payload).status_code, 200)
            self.assertEqual(self.http('/v2/messages', {**payload, 'deep': False}).status_code, 400)
        self.assertEqual(observed, [('Dá uma olhada nesse anexo.', contents, True, level, self.cid)])
        self.assertEqual(api.conversation_id_ativa, 999)
        self.assertEqual(chats.contar_mensagens(self.cid), 2)
        history = self.http('/v2/history', {'conversation_id': self.cid}).json()['items']
        self.assertNotIn('path', history[0]['attachments'][0])
        preview = self.http('/v2/files', {'action': 'attachment', 'conversation_id': self.cid,
                            'message_id': history[0]['id'], 'index': 0}).json()
        self.assertEqual(preview['text_preview'], contents.decode('utf-8'))
        download = '/v2/download?cid=' + str(self.cid) + '&id=' + preview['artifact_id']
        self.assertEqual(self.http(download).content, contents)
        other = chats.criar_conversa('Outra conversa')
        self.assertEqual(self.http(download.replace('cid=' + str(self.cid) + '&', 'cid=' + str(other) + '&')).status_code, 400)
        self.assertEqual(self.http('/v2/messages', {**payload, 'conversation_id': other, 'request_id': 'another-request-id'}).status_code, 400)

    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_rich_history_and_search_reach_older_conversation(self):
        from App.verna_ui_bridge import Api
        api = Api()
        self.addCleanup(api._voice.close)
        self.server.api = api
        chats.adicionar_mensagem(self.cid, 'user', 'Chave única: abacaxi')
        for index in range(201):
            chats.criar_conversa('Conversa posterior ' + str(index))
        self.assertNotIn(self.cid, [item['id'] for item in self.http().json()['conversations']])
        result = self.http('/v2/conversations', {'action': 'search', 'query': 'abacaxi'}).json()
        self.assertEqual(result['items'][0]['conversation_id'], self.cid)
        self.assertEqual(self.http('/v2/history', {'conversation_id': self.cid}).status_code, 200)

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
