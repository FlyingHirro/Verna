"""HostClient, discovery and failover against a real loopback LocalHost on a Mock engine.

Never touches the user's databases, model or registration file; ``start_owned`` is always a fake.
"""
import json
import os
import queue
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from App import cli_sessions, local_host
from App.cli import bootstrap
from App.cli.bootstrap import Connection, RetryDiscovery, connect, start_owned_host
from App.cli.client import HostClient, HostError, HostLost
from App.local_host import LocalHost
from tools import conversation_store as chats, workspace_store as store

DEAD_PID = 2 ** 22 + 7


def make_engine(run=None):
    engine = Mock()
    engine._cores = {}
    listeners = []
    engine.listeners = listeners
    engine._add_listener.side_effect = lambda fn: listeners.append(fn) or (lambda: listeners.remove(fn))
    engine._run_desktop_task.side_effect = run or (lambda *a, **kw: 'done')
    engine.obter_opcoes_nivel_thinking.return_value = [{'value': 'low'}, {'value': 'high'}]
    engine.obter_nivel_thinking.return_value = 'low'
    engine.cancelar_modo_autonomo.return_value = True
    engine.listar_modelos.return_value = {'directory': 'C:/models', 'models': [{'path': 'C:/models/known.gguf'}]}
    engine.selecionar_modelo.return_value = {'ok': True}
    engine.descarregar_modelo.return_value = {'ok': True}
    engine.listar_ferramentas.return_value = [{'name': 'file_ops', 'description': ''}]
    engine.listar_skills.return_value = [{'name': 'review'}]
    engine.skills_ativas.return_value = []
    engine.alternar_skill.return_value = {'ok': True, 'active': [{'name': 'review'}]}
    return engine


class Reader:
    """Consumes ``HostClient.events()`` on a background thread; the outcome lands in ``error``."""

    def __init__(self, client, after=0):
        self.client = client
        self.events = queue.Queue()
        self.error = None
        self.ended = threading.Event()
        self.thread = threading.Thread(target=self._run, args=(after,), daemon=True)
        self.thread.start()

    def _run(self, after):
        try:
            for event in self.client.events(after):
                self.events.put(event)
        except Exception as exc:  # The test inspects what ended the stream.
            self.error = exc
        finally:
            self.ended.set()

    def next(self, kind, timeout=5):
        end = time.monotonic() + timeout
        seen = []
        while time.monotonic() < end:
            try:
                event = self.events.get(timeout=max(0.01, end - time.monotonic()))
            except queue.Empty:
                break
            seen.append(event['kind'])
            if event['kind'] == kind:
                return event
        raise AssertionError(f'no {kind!r} event; saw {seen}')


class CliClientTests(unittest.TestCase):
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
        self.hosts = []
        self.connections = []
        self.readers = []
        self.owned_calls = []

    def tearDown(self):
        for host in self.hosts:
            host.stop()  # Ends every stream before the readers are closed.
        for connection in self.connections:
            connection.close()
        for reader in self.readers:
            reader.client.close_events()
            reader.thread.join(5)

    def start_host(self, owner='desktop', engine=None, register=True):
        engine = engine or make_engine()
        host = LocalHost(engine, owner, self.registration)
        host.start()
        self.hosts.append(host)
        if register:
            self.assertTrue(host.register())
        return engine, host

    def fake_start_owned(self, registration):
        self.assertEqual(Path(registration), self.registration)
        engine, host = self.start_host('cli')
        self.owned_calls.append((engine, host))
        return engine, host

    def refuse_start_owned(self, registration):
        raise AssertionError('must attach, not start an owner')

    def connect(self, start_owned=None):
        connection = connect(str(self.folder), registration=self.registration,
                             start_owned=start_owned or self.fake_start_owned)
        self.connections.append(connection)
        return connection

    def client_for(self, host):
        return HostClient(f'http://127.0.0.1:{host.port}', host.token)

    def reader(self, client, after=0):
        reader = Reader(client, after)
        self.readers.append(reader)
        return reader

    # --- discovery ---------------------------------------------------------

    def test_connect_attaches_to_live_host(self):
        _, host = self.start_host('desktop')
        connection = self.connect(self.refuse_start_owned)
        self.assertIsNone(connection.owned)
        self.assertEqual(connection.owner, 'desktop')
        self.assertEqual(connection.folder, str(self.folder))
        self.assertEqual(connection.client.health()['instance'], host.instance)

    def test_connect_starts_owner_when_registration_missing_or_dead(self):
        connection = self.connect()
        self.assertEqual(len(self.owned_calls), 1)
        engine, host = self.owned_calls[0]
        self.assertEqual(connection.owner, 'cli')
        self.assertEqual(connection.owned, (engine, host))
        self.assertEqual(connection.client.health()['instance'], host.instance)
        connection.close()
        self.assertIsNone(host.server)
        engine._stop.assert_called_once_with()
        self.assertFalse(self.registration.exists())
        connection.close()  # Idempotent.
        engine._stop.assert_called_once_with()
        # A registration whose pid is dead counts as missing.
        self.registration.write_text('{"pid": %d, "port": 1, "token": "t", "owner": "desktop", "instance": "x"}'
                                     % DEAD_PID, encoding='utf-8')
        self.assertEqual(self.connect().owner, 'cli')
        self.assertEqual(len(self.owned_calls), 2)

    def test_connect_gives_up_after_bound_when_owner_never_leaves(self):
        _, host = self.start_host('desktop')
        host.server.shutdown()  # Registered and pid alive, but nobody answers.
        host.server.server_close()
        calls, waits = [], []
        with patch.object(bootstrap, 'WAIT_BOUND', 0.6), patch.object(bootstrap, 'WAIT_DELAY', 0.1):
            with self.assertRaises(HostLost) as caught:
                connect(str(self.folder), registration=self.registration,
                        start_owned=lambda r: calls.append(r), on_wait=lambda: waits.append(1))
        self.assertIn('Could not reach the running Verna engine', str(caught.exception))
        self.assertEqual(calls, [])
        self.assertEqual(waits, [1])  # Announced once.

    def test_connect_waits_for_closing_owner_then_takes_over(self):
        _, host = self.start_host('desktop')
        host.stop(unregister=False)  # Stops serving, registration stays and is flagged closing.
        self.assertTrue(json.loads(self.registration.read_text(encoding='utf-8')).get('closing'))
        removed = []
        threading.Timer(1.0, lambda: (self.registration.unlink(), removed.append(time.monotonic()))).start()
        calls, waits = [], []

        def start_owned(registration):
            calls.append(time.monotonic())
            return self.fake_start_owned(registration)

        with patch.object(bootstrap, 'WAIT_DELAY', 0.1):
            connection = self.connect_with(start_owned, waits)
        self.assertEqual(len(calls), 1)
        self.assertTrue(removed and calls[0] >= removed[0])
        self.assertEqual(waits, [1])
        self.assertEqual(connection.owner, 'cli')

    def connect_with(self, start_owned, waits):
        connection = connect(str(self.folder), registration=self.registration, start_owned=start_owned,
                             on_wait=lambda: waits.append(1))
        self.connections.append(connection)
        return connection

    def test_connect_retries_discovery_after_losing_registration_race(self):
        winner = {}

        def start_owned(registration):
            if not winner:  # Another terminal registered first while we were starting.
                winner['host'] = self.start_host('cli')[1]
                raise RetryDiscovery('lost the race')
            raise AssertionError('must attach to the winner')

        with patch.object(bootstrap, 'RETRY_DELAY', 0):
            connection = self.connect(start_owned)
        self.assertIsNone(connection.owned)
        self.assertEqual(connection.client.health()['instance'], winner['host'].instance)

    def test_lost_host_raises_and_reconnect_becomes_owner(self):
        _, desktop = self.start_host('desktop')
        connection = self.connect(self.refuse_start_owned)
        connection.client.open_session(str(self.folder))
        desktop.stop()
        self.assertFalse(self.registration.exists())
        with self.assertRaises(HostLost):
            connection.client.health()
        with self.assertRaises(HostLost):
            connection.client.send('hello', permission='ask')
        again = self.connect()
        self.assertEqual(len(self.owned_calls), 1)
        self.assertEqual(again.owner, 'cli')
        self.assertIsNotNone(again.owned)

    # --- start_owned_host ------------------------------------------------------

    def fake_engine_module(self):
        engines = []

        class FakeEngine:
            def __init__(self, headless=False):
                self.headless = headless
                self.mock = make_engine()
                self._add_listener = self.mock._add_listener
                self._start_headless = Mock()
                self._stop = Mock()
                engines.append(self)

        module = types.ModuleType('App.engine')
        module.VernaEngine = FakeEngine
        patcher = patch.dict(sys.modules, {'App.engine': module})
        patcher.start()
        self.addCleanup(patcher.stop)
        return engines

    def test_start_owned_host_starts_headless_engine_and_registers(self):
        engines = self.fake_engine_module()
        engine, host = start_owned_host(self.registration)
        self.hosts.append(host)
        self.assertIs(engine, engines[0])
        self.assertTrue(engine.headless)
        engine._start_headless.assert_called_once_with()
        self.assertEqual(host.owner, 'cli')
        self.assertEqual(local_host.read_registration(self.registration)['instance'], host.instance)

    def test_start_owned_host_race_stops_both_and_retries(self):
        engines = self.fake_engine_module()
        with patch.object(LocalHost, 'register', return_value=False), \
                patch.object(LocalHost, 'stop', autospec=True, side_effect=LocalHost.stop) as stop:
            with self.assertRaises(RetryDiscovery):
                start_owned_host(self.registration)
        engines[0]._stop.assert_called_once_with()
        stop.assert_called_once()
        self.assertIsNone(stop.call_args.args[0].server)
        # A live registration from someone else: no engine is even started.
        self.start_host('desktop')
        with self.assertRaises(RetryDiscovery):
            start_owned_host(self.registration)
        self.assertEqual(len(engines), 1)

    # --- client --------------------------------------------------------------

    def test_events_yields_and_raises_host_lost_on_close(self):
        engine, host = self.start_host('cli')
        cid = chats.criar_conversa('a')
        client = self.client_for(host)
        session = client.open_session(str(self.folder), conversation_id=cid)
        self.assertEqual((client.client_id, client.conversation_id), (session['client_id'], cid))
        reader = self.reader(client)
        time.sleep(0.2)
        for listener in list(engine.listeners):
            listener('text', {'conversation_id': cid, 'kind': 'delta', 'text': 'hi'})
        self.assertEqual(reader.next('text')['data']['text'], 'hi')
        host.stop()
        reader.next('host_closing')
        self.assertTrue(reader.ended.wait(5))
        self.assertIsInstance(reader.error, HostLost)
        self.assertGreater(client.last_seq, 0)

    def test_close_events_ends_blocked_reader_quietly(self):
        _, host = self.start_host('desktop')
        connection = self.connect(self.refuse_start_owned)
        connection.client.open_session(str(self.folder))
        reader = self.reader(connection.client)
        time.sleep(0.3)  # Blocked inside the stream read.
        started = time.monotonic()
        connection.close()
        self.assertTrue(reader.ended.wait(5))
        self.assertLess(time.monotonic() - started, 5)
        self.assertIsNone(reader.error)
        self.assertIsNotNone(host.server)  # Attached connections never stop someone else's host.

    def test_send_confirm_and_finished_round_trip(self):
        answers = queue.Queue()

        def run(cid, text, attachments=None, deep=False, autonomous=False, **kw):
            answers.put(kw['channel'].confirm('task-1', cid, 'write_file', {'path': 'x.txt'}))
            return f'done: {text}'

        engine, host = self.start_host('cli', make_engine(run))
        client = self.client_for(host)
        client.open_session(str(self.folder))
        reader = self.reader(client)
        request_id = client.send('hello', autonomous=True, deep=True, thinking='high', permission='trusted_project')
        confirm = reader.next('confirm')['data']
        self.assertEqual(confirm['name'], 'write_file')
        client.confirm(confirm['id'], 'conversation')
        self.assertEqual(answers.get(timeout=5), 'conversation')
        finished = reader.next('finished')['data']
        self.assertEqual((finished['request_id'], finished['result'], finished['status']),
                         (request_id, 'done: hello', 'completed'))
        self.assertEqual(client.conversation_id, finished['conversation_id'])
        call = engine._run_desktop_task.call_args
        self.assertEqual((call.args[3], call.args[4]), (True, True))
        # An autonomous turn the user starts runs at yolo (permissions.autonomous_level).
        self.assertEqual((call.kwargs['thinking'], call.kwargs['permission_level']), ('high', 'yolo'))

    def test_http_error_surfaces_message(self):
        release = threading.Event()
        self.addCleanup(release.set)
        _, host = self.start_host('cli', make_engine(lambda *a, **kw: release.wait(10) and 'done'))
        client = self.client_for(host)
        client.open_session(str(self.folder))
        reader = self.reader(client)
        client.send('first', permission='ask')
        with self.assertRaises(HostError) as caught:
            client.send('second', permission='ask')
        self.assertEqual(caught.exception.status, 409)
        self.assertEqual(str(caught.exception), 'Wait for the current answer to finish or cancel it.')
        with self.assertRaises(HostError) as caught:
            client.set_model('C:/elsewhere/x.gguf')
        self.assertEqual(caught.exception.status, 400)
        self.assertIn('model library', str(caught.exception))
        self.assertEqual(client.cancel(), {'ok': True})  # Running: the client's turn is cancelled.
        release.set()
        reader.next('finished')

    def test_changes_and_undo_routes(self):
        from App import file_undo
        engine, host = self.start_host('cli')
        cid = chats.criar_conversa('a')
        cli_sessions.bind(cid, str(self.folder))
        task = store.save('task', {'conversation_id': cid, 'objective': 'Edit', 'started': time.time(),
                                   'status': 'completed'})
        target = self.folder / 'a.txt'
        target.write_bytes(b'old')
        before, _ = file_undo._snapshot(target)
        target.write_bytes(b'new')
        after, _ = file_undo._snapshot(target)
        name = os.path.normcase(str(target))
        with file_undo._connect() as conn:
            conn.execute("INSERT INTO file_undo (action_id, task_id, conversation_id, path, state, original, before, after)"
                         " VALUES (NULL, ?, ?, ?, 'changed', ?, ?, ?)", (task['id'], cid, name, b'old', before, after))
        client = self.client_for(host)
        client.open_session(str(self.folder), conversation_id=cid)
        changes = client.changes()
        self.assertEqual(changes['tasks'][0]['task_id'], task['id'])
        self.assertEqual(changes['tasks'][0]['files'][0]['path'], name)
        self.assertIn('+new', changes['tasks'][0]['files'][0]['diff'])
        self.assertIsNone(client.changes(diffs=False)['tasks'][0]['files'][0]['diff'])
        self.assertEqual(client.undo(task['id'], [name])['results'], [{'path': name, 'ok': True, 'state': 'restored'}])
        self.assertEqual(target.read_bytes(), b'old')
        with self.assertRaises(HostError):
            client.undo('missing', [name])

    def test_passthrough_routes(self):
        engine, host = self.start_host('cli')
        cid = chats.criar_conversa('a')
        cli_sessions.bind(cid, str(self.folder))  # Created by a terminal in this folder.
        client = self.client_for(host)
        self.assertEqual(client.health()['owner'], 'cli')
        client.open_session(str(self.folder), conversation_id=cid)
        reader = self.reader(client)
        self.assertEqual(client.tools(), [{'name': 'file_ops', 'description': ''}])
        self.assertEqual(client.thinking(), {'options': [{'value': 'low'}, {'value': 'high'}], 'current': 'low'})
        self.assertEqual(client.models()['models'], [{'path': 'C:/models/known.gguf'}])
        self.assertTrue(client.set_model('C:/models/known.gguf')['ok'])
        self.assertEqual(reader.next('model')['data'], {'path': 'C:/models/known.gguf', 'unloaded': False})
        self.assertTrue(client.unload_model()['ok'])
        self.assertTrue(reader.next('model')['data']['unloaded'])
        self.assertEqual(client.skills(), {'catalog': [{'name': 'review'}], 'active': []})
        self.assertTrue(client.set_skill('review', True)['ok'])
        engine.alternar_skill.assert_called_once_with(cid, 'review', True)
        self.assertEqual([c['id'] for c in client.conversations(str(self.folder))], [cid])
        self.assertEqual(set(client.history(cid)), {'items', 'offset', 'total', 'has_more'})
        self.assertIn('items', client.history(cid, offset=0))
        self.assertEqual(client.state()['conversation_id'], cid)
        client.conversation('rename', title='Renamed')
        engine.renomear_conversa.assert_called_once_with(cid, 'Renamed')
        self.assertIsNone(client.conversation('new')['conversation_id'])
        self.assertIsNone(client.conversation_id)
        client.conversation('open', conversation_id=cid)
        self.assertEqual(client.conversation_id, cid)
        self.assertEqual(client.cancel(), {'ok': False})  # Idle: nothing of this client's to cancel.
        engine.cancelar_modo_autonomo.assert_not_called()
        with self.assertRaises(HostError):
            client.menu('missing', None)
        # continue_latest maps to the host's `continue` flag.
        self.assertEqual(client.open_session(str(self.folder), continue_latest=True)['conversation_id'], cid)

    def test_ignores_proxy_environment(self):
        _, host = self.start_host('desktop')
        with patch.dict(os.environ, {'HTTP_PROXY': 'http://127.0.0.1:9', 'http_proxy': 'http://127.0.0.1:9',
                                     'NO_PROXY': '', 'no_proxy': ''}):
            self.assertTrue(self.client_for(host).health()['ok'])

    def test_model_load_calls_wait_for_the_load(self):
        _, host = self.start_host('desktop')
        client = self.client_for(host)
        seen = []
        real = requests.Session.request

        def request(session, method, url, **kw):
            seen.append((url.rsplit('/', 1)[-1], kw.get('timeout')))
            return real(session, method, url, **kw)

        with patch.object(requests.Session, 'request', request):
            client.set_model('C:/models/known.gguf')
            client.unload_model()
            client.models()
        self.assertEqual([url for url, _ in seen], ['model', 'model', 'models'])
        self.assertGreaterEqual(seen[0][1], 600)  # llama-server loads synchronously.
        self.assertGreaterEqual(seen[1][1], 600)
        self.assertEqual(seen[2][1], 10)

    def test_backend_routes(self):
        engine, host = self.start_host('cli')
        engine.obter_backend.return_value = {'ok': True, 'backend': 'llamacpp',
                                             'strata': {'preset': 'Fast', 'installed': True, 'url': 'x', 'state': {}}}
        engine.listar_presets_strata.return_value = {'ok': True, 'presets': [{'name': 'Fast', 'model': 'm', 'context': 8}]}
        engine.definir_backend.return_value = {'ok': True, 'backend': 'strata', 'preset': 'Fast'}
        client = self.client_for(host)
        client.open_session(str(self.folder))
        reader = self.reader(client)
        self.assertEqual(client.backend(), {'backend': 'llamacpp', 'strata': {'preset': 'Fast', 'installed': True}})
        self.assertEqual(client.backend_presets(), {'presets': [{'name': 'Fast', 'model': 'm', 'context': 8}]})
        seen = []
        real = requests.Session.request

        def request(session, method, url, **kw):
            seen.append((url.rsplit('/', 1)[-1], kw.get('timeout'), kw.get('json')))
            return real(session, method, url, **kw)

        with patch.object(requests.Session, 'request', request):
            self.assertEqual(client.set_backend('strata', 'Fast')['backend'], 'strata')
        self.assertEqual(seen[0][0], 'backend')
        self.assertGreaterEqual(seen[0][1], 600)  # Switching can stop and start a server.
        self.assertEqual((seen[0][2]['backend'], seen[0][2]['preset'], seen[0][2]['client_id']),
                         ('strata', 'Fast', client.client_id))
        engine.definir_backend.assert_called_once_with('strata', 'Fast')
        self.assertEqual(reader.next('model')['data']['backend'], 'strata')
        with self.assertRaises(HostError) as caught:
            client.set_backend('ollama')
        self.assertEqual(caught.exception.status, 400)

    def test_owner_close_releases_engine_before_registration(self):
        engine, host = self.start_host('cli')
        seen = {}

        def stop_engine():
            seen['registered'] = self.registration.exists()
            seen['serving'] = host.server is not None

        engine._stop.side_effect = stop_engine
        Connection(self.client_for(host), 'cli', (engine, host)).close()
        engine._stop.assert_called_once_with()
        # Clients were told and the host stopped serving first; the registration goes last,
        # so a new terminal never starts an engine while this one still holds the GPU.
        self.assertEqual(seen, {'registered': True, 'serving': False})
        self.assertFalse(self.registration.exists())

    def test_events_requires_session(self):
        _, host = self.start_host('desktop')
        with self.assertRaises(RuntimeError):
            next(self.client_for(host).events())

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
