"""Real loopback HTTP; Mock engine. Never touches the user's databases, model or registration."""
import json
import os
import queue
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import ANY, Mock, patch

import requests

from App import cli_sessions, local_host
from App.local_host import LocalHost, live_cli_host, read_registration
from tools import conversation_store as chats, workspace_store as store

DEAD_PID = 2 ** 22 + 7


class Stream:
    """Reads one client's NDJSON event stream on a background thread."""

    def __init__(self, url, token, client_id, after=0):
        self.events = queue.Queue()
        self.seen = []
        self.response = requests.get(f'{url}/v1/events', params={'client_id': client_id, 'after': after},
                                     headers={'Authorization': 'Bearer ' + token}, stream=True, timeout=(5, 60))
        try:
            self.sock = self.response.raw._fp.fp.raw._sock  # urllib3 -> http.client -> SocketIO -> socket
        except AttributeError:
            self.sock = None
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self):
        try:
            for line in self.response.iter_lines():
                if line:
                    self.events.put(json.loads(line))
        except Exception:
            pass
        self.events.put(None)

    def next(self, kind, timeout=5, where=None):
        """Next event of ``kind`` (pings skipped); every event read is kept in ``seen``."""
        end = time.monotonic() + timeout
        while True:
            left = end - time.monotonic()
            if left <= 0:
                raise AssertionError(f'no {kind!r} event; saw {[e["kind"] for e in self.seen]}')
            try:
                event = self.events.get(timeout=left)
            except queue.Empty:
                continue
            if event is None:
                raise AssertionError(f'stream ended before {kind!r}; saw {[e["kind"] for e in self.seen]}')
            if event.get('kind') == 'ping':
                continue
            self.seen.append(event)
            if event['kind'] == kind and (where is None or where(event['data'])):
                return event

    def close(self):
        # Shut the socket first: closing a response another thread is reading can deadlock on Windows.
        try:
            if self.sock is not None:
                self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.thread.join(5)
        self.response.close()


class LocalHostTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for p in (patch.object(chats, 'DB_PATH', str(self.root / 'chats.db')),
                  patch.object(store, 'DB_PATH', self.root / 'workspace.db')):
            p.start()
            self.addCleanup(p.stop)
        self.folder = self.root / 'proj'
        self.folder.mkdir()
        self.registration = self.root / 'cli-host.json'
        self.listeners = []
        self.answers = queue.Queue()
        self.calls = []
        self.ask = None
        self.release = threading.Event()
        self.release.set()
        engine = Mock()
        engine._cores = {}
        engine._add_listener.side_effect = lambda fn: self.listeners.append(fn) or (lambda: self.listeners.remove(fn))
        engine._run_desktop_task.side_effect = self.fake_run
        engine.obter_opcoes_nivel_thinking.return_value = [{'value': 'low'}, {'value': 'high'}]
        engine.obter_nivel_thinking.return_value = 'low'
        engine.cancelar_modo_autonomo.return_value = True
        engine.listar_modelos.return_value = {'directory': 'C:/models', 'models': [{'path': 'C:/models/known.gguf'}]}
        engine.selecionar_modelo.return_value = {'ok': True}
        self.engine = engine
        self.host = LocalHost(engine, 'cli', self.registration)
        info = self.host.start()
        self.addCleanup(self.host.stop)
        self.port, self.token = info['port'], info['token']
        self.url = f'http://127.0.0.1:{self.port}'
        self.streams = []

    def tearDown(self):
        self.host.stop()  # Ends every stream first, so closing the readers never races a blocked read.
        for stream in self.streams:
            stream.close()

    def fake_run(self, cid, text, attachments=None, deep=False, autonomous=False, **kw):
        self.calls.append({'cid': cid, 'text': text, 'attachments': attachments, 'deep': deep,
                           'autonomous': autonomous, **kw})
        if self.ask == 'confirm':
            self.answers.put(kw['channel'].confirm('task-1', cid, 'write_file', {'path': 'x.txt'}))
        elif self.ask == 'menu':
            self.answers.put(kw['channel'].interact('task-1', cid, {'question': 'Which?', 'options': ['a', 'b']}))
        self.release.wait(10)
        return 'done'

    def http(self, method, path, data=None, headers=None, params=None):
        headers = {'Authorization': 'Bearer ' + self.token} if headers is None else headers
        return requests.request(method, self.url + path, json=data, params=params, headers=headers, timeout=10)

    def session(self, **extra):
        response = self.http('POST', '/v1/session', {'folder': str(self.folder), **extra})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def stream(self, client_id):
        stream = Stream(self.url, self.token, client_id)
        self.streams.append(stream)
        return stream

    def message(self, client_id, **extra):
        return self.http('POST', '/v1/message', {'client_id': client_id, 'text': 'hello', 'attachments': [],
                                                 'autonomous': False, 'deep': False, 'thinking': None,
                                                 'permission': 'ask', **extra})

    def publish(self, kind, data):
        for listener in list(self.listeners):
            listener(kind, data)

    # --- transport ---------------------------------------------------------

    def test_requires_token_and_rejects_origin_and_foreign_host(self):
        auth = {'Authorization': 'Bearer ' + self.token}
        self.assertEqual(self.http('GET', '/v1/health', headers={}).status_code, 401)
        self.assertEqual(self.http('GET', '/v1/health', headers={'Authorization': 'Bearer wrong'}).status_code, 401)
        self.assertEqual(self.http('GET', '/v1/health', headers={**auth, 'Origin': 'http://evil.test'}).status_code, 403)
        self.assertEqual(self.http('GET', '/v1/health', headers={**auth, 'Host': f'localhost:{self.port}'}).status_code, 403)
        self.assertEqual(self.http('GET', '/v1/health', headers={**auth, 'Host': 'evil.test'}).status_code, 403)
        response = self.http('GET', '/v1/health')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual((data['ok'], data['owner'], data['pid']), (True, 'cli', os.getpid()))
        self.assertEqual(data['instance'], self.host.instance)
        self.assertNotIn(self.token, response.text)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertNotIn('Access-Control-Allow-Origin', response.headers)

    def test_binds_loopback_only(self):
        self.assertEqual(self.host.server.server_address[0], '127.0.0.1')
        self.assertNotEqual(self.port, 0)

    def test_unknown_client_and_route(self):
        self.assertEqual(self.http('POST', '/v1/message', {'client_id': 'nope', 'text': 'x', 'permission': 'ask'}).status_code, 404)
        self.assertEqual(self.http('GET', '/v1/nothing').status_code, 404)

    # --- registration ------------------------------------------------------

    def write_registration(self, pid, owner='desktop', instance='other', started=None):
        started = time.time() if started is None else started
        self.registration.write_text(json.dumps({'pid': pid, 'port': 1, 'token': 't', 'owner': owner,
                                                 'instance': instance, 'started': started}), encoding='utf-8')
        return self.registration.read_bytes()

    def test_read_registration_rejects_reused_pid(self):
        import psutil
        parent = os.getppid()
        born = psutil.Process(parent).create_time()
        self.write_registration(parent, started=born + 1)
        self.assertEqual(read_registration(self.registration)['pid'], parent)
        self.write_registration(parent, started=born - 1)  # Within the clock-granularity slack.
        self.assertIsNotNone(read_registration(self.registration))
        # The pid is alive but its process was created after the host registered: a reused pid.
        self.write_registration(parent, started=born - 60)
        self.assertIsNone(read_registration(self.registration))
        self.assertTrue(self.host.register())  # A reused pid's registration is replaced.
        self.write_registration(parent, started=born + 1)
        with patch('psutil.Process', side_effect=psutil.AccessDenied(parent)):
            # Cannot inspect it (another user's or elevated process): alive; /health decides.
            self.assertEqual(read_registration(self.registration)['pid'], parent)
        with patch('psutil.Process', side_effect=psutil.NoSuchProcess(parent)):
            self.assertIsNone(read_registration(self.registration))
        self.registration.write_text(json.dumps({'pid': parent, 'port': 1, 'token': 't', 'owner': 'desktop',
                                                 'instance': 'x'}), encoding='utf-8')
        self.assertIsNone(read_registration(self.registration))  # No start time: cannot prove it is the owner.

    def test_register_does_not_overwrite_live_other_pid(self):
        before = self.write_registration(os.getppid())
        self.assertFalse(self.host.register())
        self.assertEqual(self.registration.read_bytes(), before)

    def test_register_replaces_dead_pid(self):
        self.write_registration(DEAD_PID)
        self.assertIsNone(read_registration(self.registration))
        self.assertTrue(self.host.register())
        saved = read_registration(self.registration)
        self.assertEqual({k: saved[k] for k in ('pid', 'port', 'token', 'owner', 'instance')},
                         {'pid': os.getpid(), 'port': self.port, 'token': self.token, 'owner': 'cli',
                          'instance': self.host.instance})
        self.assertIn('started', saved)
        self.assertEqual(list(self.root.glob('*.tmp')), [])

    def test_register_backs_off_when_another_process_wins_the_race(self):
        real_replace = os.replace

        def replace(src, dst):
            real_replace(src, dst)
            if Path(dst) == self.registration:  # Another process's os.replace lands right after ours.
                self.write_registration(os.getppid(), instance='winner')

        with patch('App.local_host.os.replace', side_effect=replace):
            self.assertFalse(self.host.register())
        self.assertEqual(read_registration(self.registration)['instance'], 'winner')

    def test_second_host_in_same_process_does_not_steal_registration(self):
        self.assertTrue(self.host.register())
        other = LocalHost(self.engine, 'desktop', self.registration)
        other.start()
        self.addCleanup(other.stop)
        self.assertFalse(other.register())
        self.assertEqual(read_registration(self.registration)['instance'], self.host.instance)

    def test_stop_marks_registration_closing_before_unregister(self):
        self.assertTrue(self.host.register())
        self.host.stop(unregister=False)
        saved = json.loads(self.registration.read_text(encoding='utf-8'))
        self.assertIs(saved.get('closing'), True)
        self.assertEqual(saved['instance'], self.host.instance)
        self.host.unregister()
        self.assertFalse(self.registration.exists())

    def test_stop_removes_only_own_registration(self):
        self.assertTrue(self.host.register())
        self.host.stop()
        self.assertFalse(self.registration.exists())
        other = LocalHost(self.engine, 'cli', self.registration)
        other.start()
        self.assertTrue(other.register())
        before = self.write_registration(os.getppid(), instance='someone-else')
        other.stop()
        self.assertEqual(self.registration.read_bytes(), before)

    def test_live_cli_host_ignores_own_pid_and_desktop(self):
        self.write_registration(os.getppid(), owner='cli')
        self.assertEqual(live_cli_host(self.registration)['pid'], os.getppid())
        self.write_registration(os.getppid(), owner='desktop')
        self.assertIsNone(live_cli_host(self.registration))
        self.write_registration(os.getpid(), owner='cli')
        self.assertIsNone(live_cli_host(self.registration))
        self.registration.write_text('not json', encoding='utf-8')
        self.assertIsNone(read_registration(self.registration))

    # --- sessions and events ----------------------------------------------

    def test_session_continue_picks_newest_folder_conversation(self):
        old, new, elsewhere = (chats.criar_conversa(t) for t in ('old', 'new', 'elsewhere'))
        cli_sessions.bind(old, str(self.folder))
        time.sleep(0.01)
        cli_sessions.bind(new, str(self.folder))
        chats.renomear_conversa(new, 'newest')
        cli_sessions.bind(elsewhere, str(self.root))
        data = self.session(**{'continue': True})
        self.assertEqual(data['conversation_id'], cli_sessions.conversations_for(str(self.folder))[0]['id'])
        self.assertIn(data['conversation_id'], (old, new))
        self.assertEqual(data['folder'], cli_sessions.normalize(str(self.folder)))
        self.assertIsNone(data['project'])
        self.assertIsNone(self.session()['conversation_id'])
        self.assertEqual(self.http('POST', '/v1/session', {'folder': str(self.folder), 'conversation_id': 99999}).status_code, 400)
        self.assertEqual(self.http('POST', '/v1/session', {'folder': str(self.root / 'missing')}).status_code, 400)

    def test_events_filtered_per_client(self):
        cid_a, cid_b = chats.criar_conversa('a'), chats.criar_conversa('b')
        a = self.session(conversation_id=cid_a)
        b = self.session(conversation_id=cid_b)
        stream_a, stream_b = self.stream(a['client_id']), self.stream(b['client_id'])
        self.assertEqual(self.http('GET', '/v1/health').json()['clients'], 2)
        self.publish('text', {'conversation_id': cid_a, 'kind': 'delta', 'text': 'for A'})
        self.publish('confirm', {'conversation_id': cid_a, 'id': 1})  # desktop approvals never leak
        self.publish('text', {'conversation_id': cid_b, 'kind': 'delta', 'text': 'for B'})
        self.assertEqual(stream_a.next('text')['data']['text'], 'for A')
        self.assertEqual(stream_b.next('text')['data']['text'], 'for B')
        self.publish('text', {'conversation_id': cid_a, 'kind': 'delta', 'text': 'A again'})
        event = stream_a.next('text')
        self.assertEqual(event['data']['text'], 'A again')
        self.assertNotIn('confirm', [e['kind'] for e in stream_a.seen])
        self.assertGreater(event['seq'], stream_a.seen[0]['seq'])

    def test_task_status_events_reach_client(self):
        cid = chats.criar_conversa('a')
        client = self.session(conversation_id=cid)
        stream = self.stream(client['client_id'])
        self.publish('task', {'conversation_id': cid, 'status': 'queued', 'id': 't1'})
        self.assertEqual(stream.next('task')['data']['status'], 'queued')

    def test_events_resume_after_cursor(self):
        cid = chats.criar_conversa('a')
        client = self.session(conversation_id=cid)
        for text in ('one', 'two'):
            self.publish('text', {'conversation_id': cid, 'kind': 'delta', 'text': text})
        first = self.stream(client['client_id'])
        seq = first.next('text', where=lambda d: d['text'] == 'one')['seq']
        first.close()
        resumed = Stream(self.url, self.token, client['client_id'], after=seq)
        self.streams.append(resumed)
        self.assertEqual(resumed.next('text')['data']['text'], 'two')

    def test_stop_publishes_host_closing_and_ends_stream(self):
        client = self.session()
        stream = self.stream(client['client_id'])
        time.sleep(0.2)
        self.host.stop()
        stream.next('host_closing')
        self.assertIsNone(stream.events.get(timeout=5))

    # --- messages ----------------------------------------------------------

    def test_message_binds_folder_and_enclosing_project(self):
        project = store.save('project', {'name': 'Proj', 'folder': str(self.root)})
        sub = self.folder / 'sub'
        sub.mkdir()
        response = self.http('POST', '/v1/session', {'folder': str(sub)})
        client = response.json()
        self.assertEqual(client['project'], {'id': project['id'], 'name': 'Proj'})
        stream = self.stream(client['client_id'])
        reply = self.message(client['client_id'], thinking='high', permission='trusted_project')
        self.assertEqual(reply.status_code, 202, reply.text)
        request_id = reply.json()['request_id']
        finished = stream.next('finished')['data']
        self.assertEqual((finished['request_id'], finished['result'], finished['status']), (request_id, 'done', 'completed'))
        call = self.calls[0]
        cid = call['cid']
        self.assertEqual(cli_sessions.folder_for(cid), cli_sessions.normalize(str(sub)))
        self.assertEqual(store.project_for(cid), project['id'])
        self.assertEqual(call['working_folder'], cli_sessions.normalize(str(sub)))
        self.assertEqual((call['origin'], call['permission_level'], call['thinking']), ('cli', 'trusted_project', 'high'))
        self.assertEqual(call['ui_request_id'], request_id)
        self.assertIsInstance(call['channel'], local_host.ClientChannel)
        self.assertEqual(self.http('GET', '/v1/state', params={'client_id': client['client_id']}).json()['conversation_id'], cid)
        # Second message reuses the conversation.
        self.message(client['client_id'])
        stream.next('finished', where=lambda d: d['request_id'] != request_id)
        self.assertEqual(self.calls[1]['cid'], cid)

    def test_finished_status_from_turn_outcome_or_error(self):
        cid = chats.criar_conversa('a')
        core = Mock()
        core._turn_outcome = {'status': 'incomplete'}
        self.engine._cores[cid] = core
        client = self.session(conversation_id=cid)
        stream = self.stream(client['client_id'])
        self.message(client['client_id'])
        self.assertEqual(stream.next('finished')['data']['status'], 'incomplete')
        self.engine._run_desktop_task.side_effect = RuntimeError('secret detail')
        self.message(client['client_id'])
        data = stream.next('finished', where=lambda d: d['status'] == 'error')['data']
        self.assertNotIn('secret detail', data['result'])

    def test_finished_status_comes_from_the_requests_task_record(self):
        cid = chats.criar_conversa('a')
        self.engine._cores[cid] = Mock(_turn_outcome={'status': 'completed'})  # Stale, from an earlier turn.

        self.engine._request_statuses = {}

        def ends(status, text):
            def run(cid, text_, attachments=None, deep=False, autonomous=False, *, ui_request_id, **kw):
                self.engine._request_statuses[ui_request_id] = status  # As the engine records it.
                return text
            return run

        client = self.session(conversation_id=cid)
        stream = self.stream(client['client_id'])
        for status, text in (('cancelled', 'The task was cancelled before it started.'),
                             ('error', 'Internal error: RuntimeError: boom')):
            self.engine._run_desktop_task.side_effect = ends(status, text)
            rid = self.message(client['client_id']).json()['request_id']
            data = stream.next('finished', where=lambda d: d['request_id'] == rid)['data']
            self.assertEqual((data['status'], data['result']), (status, text))
        self.engine._run_desktop_task.side_effect = ends({'status': 'incomplete', 'reason': 'unverified'}, 'done?')
        rid = self.message(client['client_id']).json()['request_id']
        data = stream.next('finished', where=lambda d: d['request_id'] == rid)['data']
        self.assertEqual((data['status'], data['reason']), ('incomplete', 'unverified'))
        self.assertEqual(self.engine._request_statuses, {})  # Read once, then forgotten.

    def test_second_message_same_client_conflict(self):
        self.release.clear()
        client = self.session()
        stream = self.stream(client['client_id'])
        self.assertEqual(self.message(client['client_id']).status_code, 202)
        second = self.message(client['client_id'])
        self.assertEqual(second.status_code, 409)
        self.assertIn('error', second.json())
        self.release.set()
        stream.next('finished')
        self.assertEqual(self.message(client['client_id']).status_code, 202)

    def test_invalid_permission_or_thinking_rejected(self):
        client = self.session()
        self.assertEqual(self.message(client['client_id'], permission='root').status_code, 400)
        self.assertEqual(self.message(client['client_id'], thinking='ultra').status_code, 400)
        self.assertEqual(self.message(client['client_id'], attachments=['relative.txt']).status_code, 400)
        self.assertEqual(self.message(client['client_id'], text='').status_code, 400)
        self.assertEqual(self.message(client['client_id'], autonomous='yes').status_code, 400)
        self.engine._run_desktop_task.assert_not_called()

    def test_autonomous_turns_run_at_yolo_unless_read_only(self):
        client = self.session()
        stream = self.stream(client['client_id'])
        for requested, expected in (('ask', 'yolo'), ('trusted_project', 'yolo'), ('read_only', 'read_only')):
            reply = self.message(client['client_id'], permission=requested, autonomous=True)
            self.assertEqual(reply.status_code, 202, reply.text)
            stream.next('finished')
            self.assertEqual(self.calls[-1]['permission_level'], expected)
        self.message(client['client_id'], permission='ask')
        stream.next('finished')
        self.assertEqual(self.calls[-1]['permission_level'], 'ask')  # Chat turns keep the chosen level.

    # --- approvals ---------------------------------------------------------

    def test_confirm_goes_only_to_requesting_client_and_answer_flows_back(self):
        cid = chats.criar_conversa('shared')
        a = self.session(conversation_id=cid)
        b = self.session(conversation_id=cid)
        stream_a, stream_b = self.stream(a['client_id']), self.stream(b['client_id'])
        self.ask = 'confirm'
        self.message(a['client_id'])
        confirm = stream_a.next('confirm')['data']
        self.assertEqual((confirm['name'], confirm['args'], confirm['conversation_id']), ('write_file', {'path': 'x.txt'}, cid))
        wrong = self.http('POST', '/v1/confirm', {'client_id': b['client_id'], 'id': confirm['id'], 'answer': 'yes'})
        self.assertEqual(wrong.status_code, 409)
        self.assertEqual(self.http('POST', '/v1/confirm', {'client_id': a['client_id'], 'id': confirm['id'],
                                                           'answer': 'maybe'}).status_code, 400)
        ok = self.http('POST', '/v1/confirm', {'client_id': a['client_id'], 'id': confirm['id'], 'answer': 'conversation'})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(self.answers.get(timeout=5), 'conversation')
        stream_a.next('confirm_closed', where=lambda d: d['id'] == confirm['id'])
        again = self.http('POST', '/v1/confirm', {'client_id': a['client_id'], 'id': confirm['id'], 'answer': 'yes'})
        self.assertEqual(again.status_code, 409)
        stream_a.next('finished')
        self.publish('text', {'conversation_id': cid, 'kind': 'delta', 'text': 'marker'})
        stream_b.next('text', where=lambda d: d['text'] == 'marker')
        self.assertFalse({'confirm', 'confirm_closed', 'finished'} & {e['kind'] for e in stream_b.seen})

    def test_menu_answer_flows_back(self):
        client = self.session()
        stream = self.stream(client['client_id'])
        self.ask = 'menu'
        self.message(client['client_id'])
        menu = stream.next('menu')['data']
        self.assertEqual((menu['question'], menu['options']), ('Which?', ['a', 'b']))
        ok = self.http('POST', '/v1/menu', {'client_id': client['client_id'], 'id': menu['id'], 'value': 'b'})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(self.answers.get(timeout=5), {'cancelled': False, 'answer': 'b', 'timed_out': False})
        stream.next('menu_closed')
        self.assertEqual(self.http('POST', '/v1/menu', {'client_id': client['client_id'], 'id': menu['id'],
                                                        'value': None}).status_code, 409)

    def test_cancel_resolves_pending_confirm(self):
        client = self.session()
        stream = self.stream(client['client_id'])
        self.ask = 'confirm'
        self.message(client['client_id'])
        confirm = stream.next('confirm')['data']
        response = self.http('POST', '/v1/cancel', {'client_id': client['client_id']})
        self.assertEqual(response.status_code, 200)
        self.assertIs(self.answers.get(timeout=5), False)
        stream.next('confirm_closed', where=lambda d: d['id'] == confirm['id'])
        self.engine.cancelar_modo_autonomo.assert_called_with(self.calls[0]['cid'], request_id=ANY)

    def test_disconnected_client_declines_pending_confirm(self):
        with patch.object(local_host, 'DISCONNECT_GRACE', 0.2):
            client = self.session()  # never opens an event stream
            self.ask = 'confirm'
            started = time.monotonic()
            self.assertEqual(self.message(client['client_id']).status_code, 202)
            self.assertIs(self.answers.get(timeout=5), False)
            self.assertLess(time.monotonic() - started, 4)

    def test_idle_client_cancel_does_not_cancel_shared_conversation(self):
        self.release.clear()
        self.addCleanup(self.release.set)
        cid = chats.criar_conversa('shared')
        a = self.session(conversation_id=cid)
        b = self.session(conversation_id=cid)
        self.stream(a['client_id'])
        self.stream(b['client_id'])
        self.assertEqual(self.message(a['client_id']).status_code, 202)
        response = self.http('POST', '/v1/cancel', {'client_id': b['client_id']})
        self.assertEqual((response.status_code, response.json()['ok']), (200, False))
        self.engine.cancelar_modo_autonomo.assert_not_called()
        self.assertTrue(self.http('POST', '/v1/cancel', {'client_id': a['client_id']}).json()['ok'])
        self.engine.cancelar_modo_autonomo.assert_called_once_with(cid, request_id=ANY)

    def test_conversation_is_created_outside_the_host_lock(self):
        held = []
        original = chats.criar_conversa

        def create(*args, **kwargs):
            held.append(self.host.condition._is_owned())
            return original(*args, **kwargs)

        client = self.session()
        stream = self.stream(client['client_id'])
        with patch.object(chats, 'criar_conversa', side_effect=create):
            self.assertEqual(self.message(client['client_id']).status_code, 202)
        stream.next('finished')
        self.assertEqual(held, [False])

    def test_open_conversation_does_sqlite_work_outside_the_host_lock(self):
        cid = chats.criar_conversa('a')
        held = []
        real_exists, real_folder = chats.conversa_existe, cli_sessions.folder_for
        client = self.session()
        with patch.object(chats, 'conversa_existe',
                          side_effect=lambda c: held.append(self.host.condition._is_owned()) or real_exists(c)), \
                patch.object(cli_sessions, 'folder_for',
                             side_effect=lambda c: held.append(self.host.condition._is_owned()) or real_folder(c)):
            response = self.http('POST', '/v1/conversation', {'client_id': client['client_id'], 'action': 'open',
                                                              'conversation_id': cid})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(held)
        self.assertFalse(any(held))

    def test_resume_never_rebinds_and_uses_the_conversations_folder(self):
        desktop_chat = chats.criar_conversa('made in the desktop')
        elsewhere = self.root / 'elsewhere'
        elsewhere.mkdir()
        other_chat = chats.criar_conversa('made by a terminal elsewhere')
        cli_sessions.bind(other_chat, str(elsewhere))
        own = cli_sessions.normalize(str(self.folder))
        # Resuming by id at startup.
        opened = self.session(conversation_id=other_chat)
        self.assertEqual(opened['folder'], cli_sessions.normalize(str(elsewhere)))
        self.assertEqual(cli_sessions.folder_for(other_chat), cli_sessions.normalize(str(elsewhere)))
        stream = self.stream(opened['client_id'])
        self.message(opened['client_id'])
        stream.next('finished')
        self.assertEqual(self.calls[-1]['working_folder'], cli_sessions.normalize(str(elsewhere)))
        # A desktop conversation is never bound to the terminal's folder; tools run in the terminal's folder.
        result = self.http('POST', '/v1/conversation', {'client_id': opened['client_id'], 'action': 'open',
                                                        'conversation_id': desktop_chat}).json()
        self.assertEqual(result['folder'], own)
        self.assertIsNone(cli_sessions.folder_for(desktop_chat))
        plain = self.session(conversation_id=desktop_chat)
        self.assertEqual(plain['folder'], own)
        self.assertIsNone(cli_sessions.folder_for(desktop_chat))
        # A new conversation belongs to the terminal's own folder again.
        result = self.http('POST', '/v1/conversation', {'client_id': opened['client_id'], 'action': 'open',
                                                        'conversation_id': other_chat}).json()
        self.assertEqual(result['folder'], cli_sessions.normalize(str(elsewhere)))
        result = self.http('POST', '/v1/conversation', {'client_id': opened['client_id'], 'action': 'new'}).json()
        self.assertEqual(result['folder'], own)
        self.message(opened['client_id'])
        stream.next('finished', where=lambda d: d['conversation_id'] not in (other_chat, desktop_chat))
        self.assertEqual(self.calls[-1]['working_folder'], own)

    def test_engine_value_errors_reach_clients_in_english(self):
        client = self.session()
        cid = chats.criar_conversa('a')
        self.http('POST', '/v1/conversation', {'client_id': client['client_id'], 'action': 'open',
                                               'conversation_id': cid})
        self.engine.renomear_conversa.side_effect = ValueError('Título inválido para a conversa.')
        response = self.http('POST', '/v1/conversation', {'client_id': client['client_id'], 'action': 'rename',
                                                          'title': 'New title'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['error'], 'Could not rename the conversation. Check the Verna app for details.')

    def test_engine_refusals_reach_clients_in_english(self):
        client = self.session()
        self.engine.selecionar_modelo.return_value = {'ok': False, 'error': 'Aguarde a geração terminar.'}
        response = self.http('POST', '/v1/model', {'path': 'C:/models/known.gguf'})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['error'], 'Wait for the current answer to finish.')
        self.engine.descarregar_modelo.return_value = {'ok': False, 'error': 'Falha estranha no llama.cpp'}
        error = self.http('POST', '/v1/model', {'unload': True}).json()['error']
        self.assertEqual(error, 'Could not change the model. Check the Verna app for details.')
        cases = [('Aguarde a resposta terminar para desativar a skill.', 'Wait for the answer to finish before changing skills.'),
                 ('A skill review não está ativa.', 'That skill is not active.'),
                 ('Erro desconhecido', 'Could not change the skill. Check the Verna app for details.')]
        for engine_error, expected in cases:
            self.engine.alternar_skill.return_value = {'ok': False, 'active': [], 'error': engine_error}
            response = self.http('POST', '/v1/skill', {'client_id': client['client_id'], 'name': 'review', 'active': False})
            self.assertEqual((response.status_code, response.json()['error']), (409, expected))

    def test_confirm_timeout_raises_operation_stopped(self):
        from tools import execution_control
        client = self.session()
        stream = self.stream(client['client_id'])
        errors = queue.Queue()

        def run(cid, *args, **kw):
            try:
                kw['channel'].confirm('task-1', cid, 'write_file', {})
                errors.put(None)
            except execution_control.OperationStopped as exc:
                errors.put(exc.status)
            return 'done'

        self.engine._run_desktop_task.side_effect = run
        with patch.object(local_host, 'APPROVAL_TIMEOUT', 0.3):
            self.message(client['client_id'])
            confirm = stream.next('confirm')['data']
            self.assertEqual(errors.get(timeout=5), 'timeout')
        stream.next('confirm_closed', where=lambda d: d['id'] == confirm['id'])

    def test_stop_cancels_the_task_before_its_approval_wakes_it(self):
        from tools import execution_control
        client = self.session()
        stream = self.stream(client['client_id'])
        order = queue.Queue()
        self.engine.cancelar_modo_autonomo.side_effect = lambda *a, **kw: order.put('cancel') or True

        def run(cid, *args, **kw):
            try:
                kw['channel'].confirm('task-1', cid, 'fetch_page', {'url': 'https://a.example'})
                order.put('declined')  # Would let the task call the model again.
            except execution_control.OperationStopped as exc:
                order.put(exc.status)
            return 'done'

        self.engine._run_desktop_task.side_effect = run
        self.message(client['client_id'])
        stream.next('confirm')
        self.host.stop()
        self.assertEqual([order.get(timeout=5), order.get(timeout=5)], ['cancel', 'cancelled'])

    def test_disconnect_cancels_running_task(self):
        self.release.clear()
        self.addCleanup(self.release.set)
        with patch.object(local_host, 'DISCONNECT_GRACE', 0.2):
            client = self.session()
            stream = self.stream(client['client_id'])
            self.assertEqual(self.message(client['client_id']).status_code, 202)
            time.sleep(0.5)
            self.engine.cancelar_modo_autonomo.assert_not_called()  # Connected: keeps running.
            stream.close()
            end = time.monotonic() + 5
            while not self.engine.cancelar_modo_autonomo.called and time.monotonic() < end:
                time.sleep(0.05)
            self.engine.cancelar_modo_autonomo.assert_called_with(self.calls[0]['cid'], request_id=ANY)

    def test_attachment_only_message_uses_english_prompt(self):
        attachment = self.folder / 'notes.txt'
        attachment.write_text('x', encoding='utf-8')
        client = self.session()
        stream = self.stream(client['client_id'])
        self.assertEqual(self.message(client['client_id'], text='', attachments=[str(attachment)]).status_code, 202)
        stream.next('finished')
        self.assertEqual(self.calls[0]['text'], 'Take a look at this attachment.')

    def test_closed_stream_declines_pending_confirm(self):
        with patch.object(local_host, 'DISCONNECT_GRACE', 0.2):
            client = self.session()
            stream = self.stream(client['client_id'])
            self.ask = 'confirm'
            self.message(client['client_id'])
            stream.next('confirm')
            stream.close()
            self.assertIs(self.answers.get(timeout=5), False)

    # --- engine passthrough routes -----------------------------------------

    def test_models_thinking_and_model_switch(self):
        client = self.session()
        stream = self.stream(client['client_id'])
        # The host reads the runtime through the dispatcher (llama.cpp here: the suite never follows the user's choice).
        with patch('tools.inference_backend.runtime_settings', return_value={'loaded': True, 'model': 'm', 'context': 8192}):
            models = self.http('GET', '/v1/models').json()
            state = self.http('GET', '/v1/state', params={'client_id': client['client_id']}).json()
        self.assertEqual((models['models'], models['loaded'], models['backend']),
                         ([{'path': 'C:/models/known.gguf'}], True, 'llamacpp'))
        self.assertEqual((state['owner'], state['model'], state['context'], state['loaded'], state['backend']),
                         ('cli', 'm', 8192, True, 'llamacpp'))
        self.engine.listar_presets_strata.assert_not_called()
        self.assertEqual(state['folder'], cli_sessions.normalize(str(self.folder)))
        self.assertEqual(self.http('GET', '/v1/thinking').json(), {'options': [{'value': 'low'}, {'value': 'high'}],
                                                                  'current': 'low'})
        self.assertEqual(self.http('POST', '/v1/model', {'path': 'C:/elsewhere/x.gguf'}).status_code, 400)
        self.assertEqual(self.http('POST', '/v1/model', {'path': 'C:/models/known.gguf'}).status_code, 200)
        self.engine.selecionar_modelo.assert_called_once_with('C:/models/known.gguf')
        self.assertEqual(stream.next('model')['data']['path'], 'C:/models/known.gguf')
        self.engine.descarregar_modelo.return_value = {'ok': True}
        self.assertEqual(self.http('POST', '/v1/model', {'unload': True}).status_code, 200)
        self.assertTrue(stream.next('model')['data']['unloaded'])

    def test_setup_overrides_a_user_strata_choice(self):
        """A machine where the user picked Strata still runs this class's llama.cpp-path tests on llama.cpp."""
        from tools import inference_backend
        chosen = self.root / 'user-inference.json'
        chosen.write_text(json.dumps({'backend': 'strata', 'strata': {'preset': 'Qwen Flash'}}), encoding='utf-8')
        with patch.dict(os.environ, {'VERNA_INFERENCE_CONFIG': str(chosen)}):
            self.assertEqual(inference_backend.name(), 'strata')
            seen = []
            case = LocalHostTests('test_models_thinking_and_model_switch')
            original = case.test_models_thinking_and_model_switch
            case.test_models_thinking_and_model_switch = lambda: (seen.append(inference_backend.name()), original())
            result = unittest.TestResult()
            case.run(result)  # Its own setUp runs here, under the user's Strata choice.
            self.assertEqual((result.testsRun, result.failures, result.errors), (1, [], []))
            self.assertEqual(seen, ['llamacpp'])
            self.assertEqual(os.environ['VERNA_INFERENCE_CONFIG'], str(chosen))  # Restored after the case.
            self.engine.listar_modelos.assert_not_called()  # The nested case used its own engine.

    def use_strata(self, preset='Qwen Flash'):
        """Strata active through a real config/inference.json (temp), as the desktop Settings saves it."""
        path = self.root / 'inference.json'
        path.write_text(json.dumps({'backend': 'strata', 'strata': {'preset': preset}}), encoding='utf-8')
        p = patch.dict(os.environ, {'VERNA_INFERENCE_CONFIG': str(path)})
        p.start()
        self.addCleanup(p.stop)
        self.engine.listar_presets_strata.return_value = {'ok': True, 'presets': [
            {'name': 'Qwen Flash', 'model': 'Qwen3.5-35B', 'context': 131072, 'tuned': True},
            {'name': 'Gemma Fast', 'model': 'gemma-3-12b', 'context': 32768, 'tuned': False}]}
        self.engine.definir_backend.return_value = {'ok': True, 'backend': 'strata', 'preset': 'Gemma Fast'}

    def test_strata_model_routes_use_presets_never_gguf(self):
        self.use_strata()
        client = self.session()
        stream = self.stream(client['client_id'])
        with patch('tools.inference_backend.runtime_settings', return_value={'backend': 'strata', 'loaded': False}):
            models = self.http('GET', '/v1/models').json()
        self.engine.listar_modelos.assert_not_called()
        self.assertEqual(models['backend'], 'strata')
        self.assertEqual([(m['name'], m['path'], m['selected'], m['backend']) for m in models['models']],
                         [('Qwen Flash', 'Qwen Flash', True, 'strata'), ('Gemma Fast', 'Gemma Fast', False, 'strata')])
        response = self.http('POST', '/v1/model', {'path': 'C:/models/known.gguf'})  # A GGUF is not a preset.
        self.assertEqual(response.status_code, 400)
        self.assertIn('Strata', response.json()['error'])
        self.assertEqual(self.http('POST', '/v1/model', {'path': 'Gemma Fast'}).status_code, 200)
        self.engine.definir_backend.assert_called_once_with('strata', 'Gemma Fast')
        self.engine.selecionar_modelo.assert_not_called()
        self.assertEqual(stream.next('model')['data'], {'path': 'Gemma Fast', 'unloaded': False, 'backend': 'strata'})
        self.engine.descarregar_modelo.return_value = {'ok': True, 'backend': 'strata', 'loaded': False}
        with patch('tools.inference_backend.runtime_settings', return_value={'loaded': True, 'started_by_verna': False}):
            result = self.http('POST', '/v1/model', {'unload': True}).json()
        self.assertEqual((result['backend'], result['stopped']), ('strata', False))
        self.assertTrue(stream.next('model')['data']['unloaded'])
        self.engine.definir_backend.return_value = {'ok': False, 'error': 'Aguarde a geração terminar antes de trocar o backend.'}
        response = self.http('POST', '/v1/model', {'path': 'Qwen Flash'})
        self.assertEqual((response.status_code, response.json()['error']), (409, 'Wait for the current answer to finish.'))
        self.engine.listar_presets_strata.return_value = {'ok': False, 'error': 'Strata não encontrado', 'presets': []}
        response = self.http('POST', '/v1/model', {'path': 'Qwen Flash'})
        self.assertEqual(response.status_code, 409)
        self.assertIn('desktop Settings', response.json()['error'])
        self.assertIn('desktop Settings', self.http('GET', '/v1/models').json()['error'])

    def test_strata_state_shows_the_backend_model(self):
        self.use_strata()
        client = self.session()
        with patch('tools.inference_backend.runtime_settings', return_value={'backend': 'strata', 'loaded': False}), \
                patch('tools.inference_backend.metadata', return_value={'model': '', 'context': 32768}):
            state = self.http('GET', '/v1/state', params={'client_id': client['client_id']}).json()
        # Not connected yet: the preset that starts with the next message, and no guessed context.
        self.assertEqual((state['backend'], state['model'], state['context'], state['loaded']),
                         ('strata', 'Qwen Flash', None, False))
        with patch('tools.inference_backend.runtime_settings', return_value={'backend': 'strata', 'loaded': True}), \
                patch('tools.inference_backend.metadata', return_value={'model': 'qwen3.5-35b', 'context': 131072}):
            state = self.http('GET', '/v1/state', params={'client_id': client['client_id']}).json()
        self.assertEqual((state['model'], state['context'], state['loaded']), ('qwen3.5-35b', 131072, True))

    def test_conversation_actions_and_skills(self):
        cid = chats.criar_conversa('a')
        client = self.session()
        cid_client = client['client_id']
        self.assertEqual(self.http('POST', '/v1/conversation', {'client_id': cid_client, 'action': 'open',
                                                                'conversation_id': cid}).status_code, 200)
        self.assertIsNone(cli_sessions.folder_for(cid))  # A desktop conversation is never rebound.
        cli_sessions.bind(cid, str(self.folder))
        self.engine.renomear_conversa.return_value = []
        self.assertEqual(self.http('POST', '/v1/conversation', {'client_id': cid_client, 'action': 'rename',
                                                                'title': 'Renamed'}).status_code, 200)
        self.engine.renomear_conversa.assert_called_once_with(cid, 'Renamed')
        listed = self.http('GET', '/v1/conversations', params={'folder': str(self.folder)}).json()
        self.assertEqual([c['id'] for c in listed['conversations']], [cid])
        self.engine.listar_skills.return_value = [{'name': 'review'}]
        self.engine.skills_ativas.return_value = []
        self.assertEqual(self.http('GET', '/v1/skills', params={'client_id': cid_client}).json(),
                         {'catalog': [{'name': 'review'}], 'active': []})
        self.engine.alternar_skill.return_value = {'ok': True, 'active': [{'name': 'review'}]}
        self.assertEqual(self.http('POST', '/v1/skill', {'client_id': cid_client, 'name': 'review',
                                                         'active': True}).status_code, 200)
        self.engine.alternar_skill.assert_called_once_with(cid, 'review', True)
        new = self.http('POST', '/v1/conversation', {'client_id': cid_client, 'action': 'new'}).json()
        self.assertIsNone(new['conversation_id'])
        self.assertIn('items', self.http('GET', '/v1/history', params={'conversation_id': cid}).json())
        self.engine.listar_ferramentas.return_value = [{'name': 'file_ops', 'description': ''}]
        self.assertEqual(self.http('GET', '/v1/tools').json()['tools'][0]['name'], 'file_ops')

    # --- changes and undo ---------------------------------------------------

    def seed_change(self, cid, task_id, path, original, new, state='changed'):
        """A task's recorded edit: the original bytes saved, the file now holding ``new``."""
        from App import file_undo
        path = Path(path)
        path.write_bytes(original)
        before, _ = file_undo._snapshot(path)
        path.write_bytes(new)
        after, _ = file_undo._snapshot(path)
        with file_undo._connect() as conn:
            conn.execute('''INSERT INTO file_undo (action_id, task_id, conversation_id, path, state, original, before, after)
                VALUES (NULL, ?, ?, ?, ?, ?, ?, ?)''',
                         (task_id, cid, os.path.normcase(str(path)), state, original, before, after))
        return os.path.normcase(str(path))

    def changed_conversation(self, status='completed'):
        cid = chats.criar_conversa('a')
        task = store.save('task', {'conversation_id': cid, 'objective': 'Edit files', 'started': time.time(),
                                   'status': status})
        client = self.session()['client_id']
        self.assertEqual(self.http('POST', '/v1/conversation', {'client_id': client, 'action': 'open',
                                                                'conversation_id': cid}).status_code, 200)
        return cid, task['id'], client

    def test_changes_lists_files_with_capped_diffs(self):
        cid, task_id, client = self.changed_conversation()
        small = self.seed_change(cid, task_id, self.folder / 'a.txt', b'one\ntwo\n', b'one\nTWO\n')
        big = self.seed_change(cid, task_id, self.folder / 'big.txt', b'',
                               ''.join(f'line {i}\n' for i in range(500)).encode())
        data = self.http('GET', '/v1/changes', params={'client_id': client}).json()
        self.assertEqual(len(data['tasks']), 1)
        task = data['tasks'][0]
        self.assertEqual((task['task_id'], task['objective']), (task_id, 'Edit files'))
        files = {f['path']: f for f in task['files']}
        self.assertEqual(set(files), {small, big})
        self.assertEqual(files[small]['state'], 'changed')
        self.assertIn('-two', files[small]['diff'])
        self.assertIn('+TWO', files[small]['diff'])
        lines = files[big]['diff'].split('\n')
        self.assertEqual(len(lines), 201)
        self.assertEqual(lines[-1], '… more lines')

    def test_changes_binary_or_unavailable_has_no_diff(self):
        cid, task_id, client = self.changed_conversation()
        binary = self.seed_change(cid, task_id, self.folder / 'b.bin', b'\x00\x01\xf1', b'\x00\x02\xf1')
        gone = self.seed_change(cid, task_id, self.folder / 'g.txt', b'x', b'y', state='unavailable')
        listed = self.http('GET', '/v1/changes', params={'client_id': client}).json()
        files = {f['path']: f for f in listed['tasks'][0]['files']}
        self.assertEqual((files[binary]['state'], files[binary]['diff']), ('changed', None))
        self.assertEqual((files[gone]['state'], files[gone]['diff']), ('unavailable', None))
        fresh = self.session()['client_id']  # No conversation yet: nothing changed.
        self.assertEqual(self.http('GET', '/v1/changes', params={'client_id': fresh}).json(), {'tasks': []})

    def test_changes_without_diffs_skips_them(self):
        cid, task_id, client = self.changed_conversation()
        path = self.seed_change(cid, task_id, self.folder / 'a.txt', b'one\n', b'two\n')
        with patch.object(local_host, '_file_diff') as diff:
            data = self.http('GET', '/v1/changes', params={'client_id': client, 'diff': '0'}).json()
        diff.assert_not_called()
        self.assertEqual(data['tasks'][0]['files'], [{'path': path, 'state': 'changed', 'diff': None}])

    def test_changes_survive_a_sqlite_error_per_file(self):
        import sqlite3
        from App import file_undo
        cid, task_id, client = self.changed_conversation()
        path = self.seed_change(cid, task_id, self.folder / 'a.txt', b'one\n', b'two\n')
        with patch.object(file_undo, 'original_bytes', side_effect=sqlite3.OperationalError('database is locked')):
            response = self.http('GET', '/v1/changes', params={'client_id': client})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['tasks'][0]['files'], [{'path': path, 'state': 'changed', 'diff': None}])

    def test_undo_restores_selected_files_and_reports_per_file(self):
        cid, task_id, client = self.changed_conversation()
        first = self.seed_change(cid, task_id, self.folder / 'a.txt', b'old a', b'new a')
        second = self.seed_change(cid, task_id, self.folder / 'b.txt', b'old b', b'new b')
        (self.folder / 'b.txt').write_bytes(b'edited elsewhere')  # Differs from the recorded end state.
        response = self.http('POST', '/v1/undo', {'client_id': client, 'task_id': task_id, 'paths': [first, second]})
        self.assertEqual(response.status_code, 200, response.text)
        results = {r['path']: r for r in response.json()['results']}
        self.assertEqual(results[first], {'path': first, 'ok': True, 'state': 'restored'})
        self.assertFalse(results[second]['ok'])
        self.assertEqual(results[second]['state'], 'conflict')
        self.assertRegex(results[second]['error'], r'^[ -~]+$')  # English, no engine text.
        self.assertEqual((self.folder / 'a.txt').read_bytes(), b'old a')
        self.assertEqual((self.folder / 'b.txt').read_bytes(), b'edited elsewhere')
        bad = self.http('POST', '/v1/undo', {'client_id': client, 'task_id': 'nope', 'paths': [first]})
        self.assertEqual(bad.status_code, 409)
        self.assertEqual(self.http('POST', '/v1/undo', {'client_id': client, 'task_id': task_id,
                                                        'paths': []}).status_code, 400)

    def test_changes_oversized_file_has_no_diff_and_is_not_read_whole(self):
        cid, task_id, client = self.changed_conversation()
        small = self.seed_change(cid, task_id, self.folder / 'a.txt', b'one\n', b'two\n')
        large = self.seed_change(cid, task_id, self.folder / 'l.txt', b'one\n', b'x' * 100)
        with patch.object(local_host, 'DIFF_BYTES', 50), patch.object(Path, 'read_bytes') as whole:
            files = {f['path']: f for f in self.http('GET', '/v1/changes', params={'client_id': client})
                     .json()['tasks'][0]['files']}
        whole.assert_not_called()
        self.assertIsNone(files[large]['diff'])
        self.assertIn('+two', files[small]['diff'])

    def test_undo_refusals_are_english_and_restore_nothing(self):
        cid, task_id, client = self.changed_conversation()
        path = self.seed_change(cid, task_id, self.folder / 'a.txt', b'old', b'new')
        other = chats.criar_conversa('b')
        foreign = store.save('task', {'conversation_id': other, 'objective': 'x', 'started': time.time(),
                                      'status': 'completed'})['id']
        response = self.http('POST', '/v1/undo', {'client_id': client, 'task_id': foreign, 'paths': [path]})
        self.assertEqual((response.status_code, response.json()['error']),
                         (409, 'That task was not found in this conversation.'))
        response = self.http('POST', '/v1/undo', {'client_id': client, 'task_id': task_id,
                                                  'paths': [os.path.normcase(str(self.folder / 'other.txt'))]})
        self.assertEqual((response.status_code, response.json()['error']),
                         (409, 'The selection includes a file that does not belong to the task.'))
        self.assertEqual((self.folder / 'a.txt').read_bytes(), b'new')
        fresh = self.session()['client_id']
        response = self.http('POST', '/v1/undo', {'client_id': fresh, 'task_id': task_id, 'paths': [path]})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['error'], 'There is nothing to undo in this conversation yet.')

    def test_undo_refused_while_running(self):
        cid, task_id, client = self.changed_conversation()
        path = self.seed_change(cid, task_id, self.folder / 'a.txt', b'old', b'new')
        self.release.clear()
        self.assertEqual(self.message(client).status_code, 202)
        response = self.http('POST', '/v1/undo', {'client_id': client, 'task_id': task_id, 'paths': [path]})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['error'], 'Wait for the current answer to finish.')
        self.assertEqual((self.folder / 'a.txt').read_bytes(), b'new')
        self.release.set()

    # --- inference backend --------------------------------------------------

    def backend_engine(self):
        self.engine.obter_backend.return_value = {'ok': True, 'backend': 'llamacpp', 'strata': {
            'preset': 'Qwen Flash', 'url': 'http://127.0.0.1:8099', 'installed': True,
            'state': {'api_key': 'secret', 'loaded': False}}}
        self.engine.listar_presets_strata.return_value = {'ok': True, 'presets': [
            {'name': 'Qwen Flash', 'model': 'Qwen3.5-35B', 'context': 131072, 'tuned': True, 'api_key': 'x'},
            {'name': 'Gemma Fast', 'model': 'gemma-3-12b', 'context': 32768, 'tuned': False}]}
        self.engine.definir_backend.return_value = {'ok': True, 'backend': 'strata', 'preset': 'Gemma Fast'}

    def test_backend_routes_report_and_switch(self):
        self.backend_engine()
        client = self.session()['client_id']
        stream = self.stream(client)
        state = self.http('GET', '/v1/backend').json()
        self.assertEqual(state['backend'], 'llamacpp')
        self.assertEqual((state['strata']['preset'], state['strata']['installed']), ('Qwen Flash', True))
        self.assertNotIn('secret', json.dumps(state))
        presets = self.http('GET', '/v1/backend/presets').json()
        self.assertEqual(presets['presets'], [{'name': 'Qwen Flash', 'model': 'Qwen3.5-35B', 'context': 131072},
                                              {'name': 'Gemma Fast', 'model': 'gemma-3-12b', 'context': 32768}])
        response = self.http('POST', '/v1/backend', {'client_id': client, 'backend': 'strata', 'preset': 'Gemma Fast'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['backend'], 'strata')
        self.engine.definir_backend.assert_called_once_with('strata', 'Gemma Fast')
        event = stream.next('model')['data']
        self.assertEqual((event['backend'], event['path'], event['unloaded']), ('strata', 'Gemma Fast', False))
        self.engine.definir_backend.return_value = {'ok': True, 'backend': 'llamacpp', 'preset': 'Gemma Fast'}
        response = self.http('POST', '/v1/backend', {'client_id': client, 'backend': 'llamacpp'})
        self.assertEqual(response.status_code, 200, response.text)
        self.engine.definir_backend.assert_called_with('llamacpp', None)
        self.assertEqual(stream.next('model')['data']['backend'], 'llamacpp')

    def test_backend_switch_validates_input(self):
        self.backend_engine()
        client = self.session()['client_id']
        for body in ({'backend': 'ollama'}, {'backend': None}, {'backend': 'strata', 'preset': 'Unknown'},
                     {'backend': 'strata', 'preset': 7}):
            response = self.http('POST', '/v1/backend', {'client_id': client, **body})
            self.assertEqual(response.status_code, 400, body)
            self.assertTrue(response.json()['error'].isascii(), response.json())
        self.assertEqual(self.http('POST', '/v1/backend', {'backend': 'llamacpp'}).status_code, 404)  # No client.
        self.engine.definir_backend.assert_not_called()
        self.engine.listar_presets_strata.return_value = {'ok': False, 'error': 'Strata não encontrado', 'presets': []}
        response = self.http('POST', '/v1/backend', {'client_id': client, 'backend': 'strata', 'preset': 'Qwen Flash'})
        self.assertEqual(response.status_code, 409)
        self.assertNotIn('não', response.json()['error'])
        listing = self.http('GET', '/v1/backend/presets').json()
        self.assertEqual(listing['presets'], [])
        self.assertNotIn('não', listing['error'])
        self.engine.definir_backend.assert_not_called()

    def test_backend_switch_refusals_are_english(self):
        self.backend_engine()
        client = self.session()['client_id']
        self.engine.definir_backend.return_value = {'ok': False, 'error': 'Aguarde a geração terminar antes de trocar o backend.'}
        response = self.http('POST', '/v1/backend', {'client_id': client, 'backend': 'llamacpp'})
        self.assertEqual((response.status_code, response.json()['error']), (409, 'Wait for the current answer to finish.'))
        self.engine.definir_backend.return_value = {'ok': False, 'error': 'Falha ao salvar a configuração'}
        response = self.http('POST', '/v1/backend', {'client_id': client, 'backend': 'llamacpp'})
        self.assertEqual(response.status_code, 409)
        self.assertTrue(response.json()['error'].startswith('Could not switch the backend.'))

    def test_backend_switch_refused_while_running(self):
        self.backend_engine()
        self.release.clear()
        client = self.session()['client_id']
        stream = self.stream(client)
        self.assertEqual(self.message(client).status_code, 202)
        response = self.http('POST', '/v1/backend', {'client_id': client, 'backend': 'strata', 'preset': 'Qwen Flash'})
        self.assertEqual((response.status_code, response.json()['error']), (409, 'Wait for the current answer to finish.'))
        self.engine.definir_backend.assert_not_called()
        self.release.set()
        stream.next('finished')


from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
