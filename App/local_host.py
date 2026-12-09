"""Loopback host that lets `verna` terminal clients drive the process owning the model.

One host per engine-owning process (desktop or a CLI owner). Binds 127.0.0.1
only, requires a per-instance bearer token, rejects browser requests (any
``Origin``) and foreign ``Host`` headers. Each client gets its own NDJSON event
stream filtered to its conversation; approvals and menus of a client's task are
routed to that client only and are declined when it cancels or disconnects.
"""
import difflib
import hmac
import itertools
import json
import os
import secrets
import select
import socket
import sqlite3
import threading
import time
import uuid
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import psutil

from App import cli_sessions, file_undo
from tools import conversation_store as chats, execution_control as execution, permissions, workspace_store as store
from tools.toolkit_support import DATA_DIR

REGISTRATION = DATA_DIR / 'cli-host.json'
DIFF_LINES = 200  # Longest per-file diff the changes view carries.
DIFF_BYTES = 512 * 1024  # Larger files (either side) get no diff.
DISCONNECT_GRACE = 10.0  # Seconds without an event stream before a client counts as gone.
APPROVAL_TIMEOUT = 300
HEARTBEAT = 15.0
BODY_LIMIT = 1048576
TEXT_LIMIT = 200000
EVENT_BACKLOG = 4096
START_SLACK = 2.0  # Seconds; process create_time vs registration `started` clock granularity.
CONVERSATION_KINDS = frozenset({'text', 'thought', 'tool', 'progress', 'task'})
FINAL_STATUSES = frozenset({'completed', 'incomplete', 'cancelled', 'error', 'interrupted'})
_registration_lock = threading.Lock()
_live_instances = set()  # Hosts running in this process; same-pid registrations of these are never stolen.


def _alive(pid):
    return isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 and psutil.pid_exists(pid)


def _load(path):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError):
        return None
    return data if isinstance(data, dict) else None


def _owner_alive(data):
    """The pid is alive and is still the process that registered (not a reused pid)."""
    pid, started = data.get('pid'), data.get('started')
    if not _alive(pid) or isinstance(started, bool) or not isinstance(started, (int, float)):
        return False
    try:
        return psutil.Process(pid).create_time() <= started + START_SLACK
    except psutil.AccessDenied:
        return True  # Cannot inspect it (elevated or another user's): alive; /health decides.
    except psutil.NoSuchProcess:
        return False


def read_registration(path=REGISTRATION):
    data = _load(path)
    return data if data and _owner_alive(data) else None


def live_cli_host(path=REGISTRATION):
    data = read_registration(path)
    return data if data and data.get('owner') == 'cli' and data.get('pid') != os.getpid() else None


class HttpError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _bool(data, key):
    value = data.get(key, False)
    if type(value) is not bool:
        raise ValueError(f'{key} must be true or false.')
    return value


def _conversation(value):
    if isinstance(value, bool) or not str(value).isdigit() or not chats.conversa_existe(int(value)):
        raise ValueError('Conversation not found.')
    return int(value)


class Client:
    def __init__(self, host, folder, conversation_id, home=None):
        self.id = uuid.uuid4().hex
        self.host = host
        self.home = home or folder  # The terminal's own folder: new conversations belong here.
        self.folder = folder        # Where this conversation's tools run (its bound folder, else home).
        self.conversation_id = conversation_id
        self.events = deque(maxlen=EVENT_BACKLOG)
        self.seq = 0
        # Shares the host lock: a token for one conversation wakes only the
        # streams of the clients that receive it, not every stream thread.
        self.wakeup = threading.Condition(host.lock) if hasattr(host, 'lock') else threading.Condition()
        self.streams = 0
        self.last_seen = time.monotonic()
        self.running = None  # request_id of this client's task, if any.
        self.channel = ClientChannel(host, self)

    def gone(self):
        """No open event stream for DISCONNECT_GRACE seconds, or the host is closing."""
        with self.host.condition:
            return self.host.closing or (self.streams == 0 and time.monotonic() - self.last_seen > DISCONNECT_GRACE)


class ClientChannel:
    """Task 2 channel protocol: approvals/menus of this client's tasks go to this client only."""

    def __init__(self, host, client):
        self.host = host
        self.client = client
        self.pending = {}

    def confirm(self, task_id, conversation_id, name, args):
        pending = {'id': uuid.uuid4().hex, 'kind': 'confirm', 'event': threading.Event(), 'value': False}
        self._wait(pending, {'id': pending['id'], 'name': name, 'args': args or {},
                             'conversation_id': conversation_id, 'task_id': task_id})
        return pending['value']

    def interact(self, task_id, conversation_id, args):
        from tools.interaction import validate
        args = validate(args)
        pending = {'id': uuid.uuid4().hex, 'kind': 'menu', 'event': threading.Event(), 'value': None,
                   'options': args['options'], 'allow_custom': args['allow_custom']}
        answered = self._wait(pending, {'id': pending['id'], 'question': args['question'], 'options': args['options'],
                                        'allow_custom': args['allow_custom'], 'conversation_id': conversation_id,
                                        'task_id': task_id})
        return {'cancelled': pending['value'] is None, 'answer': pending['value'], 'timed_out': not answered}

    def _wait(self, pending, payload):
        if self.client.gone():
            if self.host.closing:  # Verna is exiting: end the task, don't ask the model again.
                raise execution.OperationStopped('cancelled')
            return True  # Nobody to ask: declined/cancelled.
        with self.host.condition:
            self.pending[pending['id']] = pending
            self.host.deliver(self.client, pending['kind'], payload)
        threading.Thread(target=self._watch, args=(pending,), name='verna-host-approval', daemon=True).start()
        try:
            answered = execution.wait(pending['event'], APPROVAL_TIMEOUT)
        finally:
            with self.host.condition:
                self.pending.pop(pending['id'], None)
                pending['event'].set()  # Stops the watcher; late answers get 409.
                self.host.deliver(self.client, pending['kind'] + '_closed', {'id': pending['id']})
        if not answered:  # Nobody answered in time: stop the task, like the desktop dialog.
            raise execution.OperationStopped('timeout')
        if pending.get('stopped'):
            # Declined because the host is closing: a declined result would let the task call
            # the model once more while the engine shuts down under it.
            raise execution.OperationStopped('cancelled')
        return True

    def _watch(self, pending):
        while not pending['event'].is_set():
            if self.client.gone():
                self.resolve(pending['id'], pending['kind'], None, default=True)
                return
            pending['event'].wait(min(0.25, max(0.02, DISCONNECT_GRACE / 4)))

    def resolve(self, pending_id, kind, value, default=False):
        with self.host.condition:
            pending = self.pending.get(pending_id)
            if not pending or pending['kind'] != kind or pending['event'].is_set():
                return False
            if not default:
                pending['value'] = value
            pending['event'].set()
            return True

    def decline_all(self, stop=False):
        """Answer every open request with its default; ``stop`` (the host is closing) ends the
        waiting tasks instead of handing them a declined result."""
        with self.host.condition:
            for pending in list(self.pending.values()):
                pending['stopped'] = stop
                pending['event'].set()  # Values keep their declined/cancelled defaults.


class LocalHost:
    def __init__(self, engine, owner, path=REGISTRATION):
        if owner not in ('desktop', 'cli'):
            raise ValueError('owner must be desktop or cli')
        self.engine = engine
        self.owner = owner
        self.path = Path(path)
        self.instance = uuid.uuid4().hex
        self.token = ''
        self.port = None
        self.server = None
        self.thread = None
        self.started = None
        self.closing = False
        self.lock = threading.RLock()
        self.condition = threading.Condition(self.lock)
        self.clients = {}
        self.slots = threading.BoundedSemaphore(64)
        self._unsubscribe = None

    # --- lifecycle ---------------------------------------------------------

    def start(self):
        if self.server:
            return {'port': self.port, 'token': self.token}
        self.token = secrets.token_urlsafe(32)
        self.closing = False
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), self._handler())
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.started = time.time()
        self._unsubscribe = self.engine._add_listener(self._on_engine_event)
        _live_instances.add(self.instance)
        self.thread = threading.Thread(target=self.server.serve_forever, name='verna-local-host', daemon=True)
        self.thread.start()
        return {'port': self.port, 'token': self.token}

    def register(self):
        if not self.server:
            raise RuntimeError('Start the host before registering it.')
        with _registration_lock:
            current = read_registration(self.path)
            if current and current.get('instance') != self.instance and (
                    current.get('pid') != os.getpid() or current.get('instance') in _live_instances):
                return False
            record = {'pid': os.getpid(), 'port': self.port, 'token': self.token, 'owner': self.owner,
                      'instance': self.instance, 'started': self.started}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_name(f'{self.path.name}.{os.getpid()}.{self.instance}.tmp')
            temp.write_text(json.dumps(record), encoding='utf-8')
            for attempt in range(20):
                try:
                    os.replace(temp, self.path)
                    break
                except PermissionError:  # A reader holds the file open for a moment on Windows.
                    if attempt == 19:
                        temp.unlink(missing_ok=True)
                        raise
                    time.sleep(0.05)
            # Another process may have replaced the file right after us (the lock is per process):
            # whoever's record is there now owns the registration; the caller backs off.
            saved = _load(self.path)
            return bool(saved and saved.get('instance') == self.instance)

    def stop(self, unregister=True):
        """Tell clients, stop serving and, unless ``unregister`` is False, remove the registration.

        An owning terminal passes False, stops its engine (releasing the GPU) and then calls
        ``unregister()``, so a new terminal never starts an engine while the GPU is still held.
        """
        server = self.server
        if server is None:
            if unregister:
                self.unregister()
            return
        self._mark_registration_closing()
        # Cancel running turns before declining their approvals: a declined approval wakes the
        # task, and an uncancelled task would call the model again while the engine stops.
        with self.condition:
            running = [(c.conversation_id, c.running) for c in self.clients.values()
                       if c.running is not None and c.conversation_id is not None]
        for conversation_id, request_id in running:  # Outside the lock, as in cancel_client.
            try:
                self.engine.cancelar_modo_autonomo(conversation_id, request_id=request_id)
            except Exception:
                pass
        with self.condition:
            self.closing = True
            for client in self.clients.values():
                client.channel.decline_all(stop=True)
                self.deliver(client, 'host_closing', {'instance': self.instance})
            end = time.monotonic() + 1.0
            while any(c.streams for c in self.clients.values()) and time.monotonic() < end:
                self.condition.wait(0.05)
        if self._unsubscribe:
            try:
                self._unsubscribe()
            except Exception:
                pass
            self._unsubscribe = None
        self.server = None
        server.shutdown()
        server.server_close()
        _live_instances.discard(self.instance)
        if unregister:
            self.unregister()

    def _mark_registration_closing(self):
        """Flag this host's registration ``"closing": true`` (atomic rewrite) so terminals wait, not attach."""
        with _registration_lock:
            saved = _load(self.path)
            if not saved or saved.get('instance') != self.instance:
                return
            saved['closing'] = True
            temp = self.path.with_name(f'{self.path.name}.{os.getpid()}.{self.instance}.closing.tmp')
            try:
                temp.write_text(json.dumps(saved), encoding='utf-8')
                for attempt in range(20):
                    try:
                        os.replace(temp, self.path)
                        return
                    except PermissionError:
                        time.sleep(0.05)
            except OSError:
                pass
            finally:
                temp.unlink(missing_ok=True)

    def unregister(self):
        """Remove the registration file if it is still this host's."""
        with _registration_lock:
            saved = _load(self.path)
            if saved and saved.get('instance') == self.instance:
                try:
                    self.path.unlink()
                except OSError:
                    pass

    def client_count(self):
        with self.condition:
            self._prune()
            return sum(1 for c in self.clients.values() if not c.gone())

    def _prune(self):
        for client in list(self.clients.values()):
            if client.running is None and not client.channel.pending and client.gone() \
                    and time.monotonic() - client.last_seen > 2 * DISCONNECT_GRACE:
                self.clients.pop(client.id, None)

    # --- events ------------------------------------------------------------

    def deliver(self, client, kind, data):
        with self.condition:
            client.seq += 1
            client.events.append({'seq': client.seq, 'kind': kind, 'data': data})
            client.wakeup.notify_all()

    @staticmethod
    def _events_after(client, after):
        """Events with seq > after; seqs are contiguous, so slice instead of scanning."""
        first = client.seq - len(client.events) + 1
        return list(itertools.islice(client.events, max(0, after + 1 - first), None))

    def broadcast(self, kind, data):
        with self.condition:
            for client in self.clients.values():
                self.deliver(client, kind, data)

    def _on_engine_event(self, kind, data):
        if kind not in CONVERSATION_KINDS or not isinstance(data, dict):
            return  # Desktop approvals/menus and other internals never reach terminals.
        cid = data.get('conversation_id')
        if cid is None:
            return
        with self.condition:
            for client in self.clients.values():
                if client.conversation_id is not None and str(client.conversation_id) == str(cid):
                    self.deliver(client, kind, data)

    def _stream(self, handler, client, after):
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/x-ndjson; charset=utf-8')
        handler.send_header('Transfer-Encoding', 'chunked')
        handler.send_header('Cache-Control', 'no-store')
        handler.send_header('X-Content-Type-Options', 'nosniff')
        handler.send_header('Connection', 'close')
        handler.end_headers()
        handler.close_connection = True
        sock = handler.connection

        def write(item):
            body = (json.dumps(item, ensure_ascii=False, default=str) + '\n').encode('utf-8')
            handler.wfile.write(b'%X\r\n%s\r\n' % (len(body), body))
            handler.wfile.flush()

        with self.condition:
            client.streams += 1
            client.last_seen = time.monotonic()
        try:
            last_write = time.monotonic()
            while True:
                with self.condition:
                    pending = self._events_after(client, after)
                    if not pending and not self.closing:
                        client.wakeup.wait(0.5)
                        pending = self._events_after(client, after)
                    closing = self.closing
                for event in pending:
                    write(event)
                    after = event['seq']
                    last_write = time.monotonic()
                with self.condition:
                    drained = client.seq <= after
                if closing and drained:
                    handler.wfile.write(b'0\r\n\r\n')
                    handler.wfile.flush()
                    return
                if time.monotonic() - last_write >= HEARTBEAT:
                    write({'kind': 'ping'})
                    last_write = time.monotonic()
                if _peer_closed(sock):
                    return
        except (OSError, ValueError):
            return  # Client gone.
        finally:
            with self.condition:
                client.streams -= 1
                client.last_seen = time.monotonic()
                self.condition.notify_all()

    # --- HTTP --------------------------------------------------------------

    def _handler(self):
        host = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def setup(self):
                super().setup()
                self.connection.settimeout(25)

            def log_message(self, *_):
                pass  # Never log tokens, conversation text or query strings.

            def reply(self, status, data):
                body = json.dumps(data, ensure_ascii=False, default=str).encode('utf-8')
                self.send_response(status)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Connection', 'close')
                self.end_headers()
                self.close_connection = True
                self.wfile.write(body)

            def authorized(self):
                return hmac.compare_digest(self.headers.get('Authorization', '').encode(),
                                           ('Bearer ' + host.token).encode())

            def dispatch(self):
                if not host.slots.acquire(blocking=False):
                    return self.reply(503, {'error': 'Too many connections. Try again.'})
                try:
                    # Native clients only: no browser (Origin) and no DNS-rebinding (Host) access.
                    if self.headers.get('Origin') is not None or \
                            self.headers.get('Host') != f'127.0.0.1:{host.port}':
                        return self.reply(403, {'error': 'Forbidden.'})
                    if not self.authorized():
                        return self.reply(401, {'error': 'Invalid access token.'})
                    if host.closing:
                        return self.reply(503, {'error': 'The Verna host is closing.'})
                    parts = urlsplit(self.path)
                    query = parse_qs(parts.query)
                    if self.command == 'GET' and parts.path == '/v1/events':
                        client = host.client(query.get('client_id', [''])[0])
                        after = max(0, int(query.get('after', ['0'])[0] or 0))
                        self.connection.settimeout(HEARTBEAT + 15)
                        return host._stream(self, client, after)
                    data = {}
                    if self.command == 'POST':
                        if self.headers.get('Transfer-Encoding'):
                            raise ValueError('Transfer-Encoding is not accepted.')
                        length = int(self.headers.get('Content-Length', '0'))
                        if not 0 < length <= BODY_LIMIT:
                            return self.reply(413, {'error': 'Request body is empty or too large.'})
                        if self.headers.get_content_type() != 'application/json':
                            return self.reply(415, {'error': 'Send JSON.'})
                        data = json.loads(self.rfile.read(length))
                        if not isinstance(data, dict):
                            raise ValueError('A JSON object is expected.')
                    status, result = host.route(self.command, parts.path, query, data)
                    self.reply(status, result)
                except HttpError as exc:
                    self.reply(exc.status, {'error': str(exc)})
                except (ValueError, TypeError, KeyError, UnicodeError) as exc:
                    self.reply(400, {'error': str(exc)[:500] or 'Invalid request.'})
                except (ConnectionError, TimeoutError):
                    pass
                except Exception:
                    try:
                        self.reply(500, {'error': 'The Verna host failed. Check the Verna app.'})
                    except (ConnectionError, TimeoutError, OSError):
                        pass
                finally:
                    host.slots.release()

            do_GET = dispatch
            do_POST = dispatch

        return Handler

    def client(self, client_id):
        with self.condition:
            client = self.clients.get(client_id) if isinstance(client_id, str) else None
            if client is None:
                raise HttpError(404, 'Unknown client. Open a session first.')
            return client

    def route(self, method, path, query, data):
        def arg(name):
            return query.get(name, [''])[0]

        if method == 'GET' and path == '/v1/health':
            return 200, {'ok': True, 'owner': self.owner, 'instance': self.instance, 'pid': os.getpid(),
                         'clients': self.client_count()}
        if method == 'POST' and path == '/v1/session':
            return 200, self.open_session(data)
        if method == 'POST' and path == '/v1/message':
            return self.send(data)
        if method == 'POST' and path == '/v1/cancel':
            return 200, {'ok': self.cancel_client(self.client(data.get('client_id')))}
        if method == 'POST' and path == '/v1/confirm':
            client = self.client(data.get('client_id'))
            answers = {'yes': True, 'conversation': 'conversation', 'no': False}
            if data.get('answer') not in answers or not isinstance(data.get('id'), str):
                raise ValueError('answer must be yes, conversation or no.')
            if not client.channel.resolve(data['id'], 'confirm', answers[data['answer']]):
                return 409, {'error': 'This approval has expired.'}
            return 200, {'ok': True}
        if method == 'POST' and path == '/v1/menu':
            client = self.client(data.get('client_id'))
            value = data.get('value')
            with self.condition:
                pending = client.channel.pending.get(data.get('id')) if isinstance(data.get('id'), str) else None
                if not pending or pending['kind'] != 'menu' or pending['event'].is_set():
                    return 409, {'error': 'This question has expired.'}
                if value is not None and (not isinstance(value, str) or not value.strip() or len(value) > 10000
                                          or (not pending['allow_custom'] and value not in pending['options'])):
                    raise ValueError('Choose one of the offered answers.')
                client.channel.resolve(pending['id'], 'menu', value)
            return 200, {'ok': True}
        if method == 'GET' and path == '/v1/models':
            loaded = bool(self._runtime().get('loaded'))
            backend, preset = self._backend()
            if backend == 'strata':  # Strata presets, never the llama.cpp GGUF library.
                return 200, {**self._strata_presets(preset), 'loaded': loaded}
            return 200, {**self.engine.listar_modelos(), 'backend': 'llamacpp', 'loaded': loaded}
        if method == 'POST' and path == '/v1/model':
            return self.set_model(data)
        if method == 'GET' and path == '/v1/backend':
            return 200, self.backend_state()
        if method == 'GET' and path == '/v1/backend/presets':
            return 200, self.backend_presets()
        if method == 'POST' and path == '/v1/backend':
            return self.set_backend(data)
        if method == 'GET' and path == '/v1/thinking':
            return 200, {'options': self.engine.obter_opcoes_nivel_thinking(), 'current': self.engine.obter_nivel_thinking()}
        if method == 'GET' and path == '/v1/tools':
            return 200, {'tools': self.engine.listar_ferramentas()}
        if method == 'GET' and path == '/v1/skills':
            client = self.client(arg('client_id'))
            active = self.engine.skills_ativas(client.conversation_id) if client.conversation_id is not None else []
            return 200, {'catalog': self.engine.listar_skills(), 'active': active}
        if method == 'POST' and path == '/v1/skill':
            client = self.client(data.get('client_id'))
            if not isinstance(data.get('name'), str) or not data['name'].strip():
                raise ValueError('Name a skill.')
            active = _bool(data, 'active')
            result = self.engine.alternar_skill(self.ensure_conversation(client), data['name'], active)
            if not result.get('ok'):
                return 409, {'ok': False, 'active': result.get('active'),
                             'error': _english_error(result.get('error'), 'Could not change the skill.')}
            return 200, result
        if method == 'GET' and path == '/v1/conversations':
            folder = arg('folder')
            if not folder or not os.path.isabs(folder):
                raise ValueError('folder must be an absolute path.')
            return 200, {'conversations': cli_sessions.conversations_for(folder)}
        if method == 'GET' and path == '/v1/history':
            cid = _conversation(arg('conversation_id'))
            offset = arg('offset')
            return 200, chats.pagina_mensagens(cid, offset=max(0, int(offset)) if offset else None, limite=80)
        if method == 'POST' and path == '/v1/conversation':
            return self.conversation_action(data)
        if method == 'GET' and path == '/v1/state':
            client = self.client(arg('client_id'))
            runtime = self._runtime()
            backend, preset = self._backend()
            model, context = runtime.get('model'), runtime.get('context')
            if backend == 'strata':
                # The served model's name once connected, else the preset that starts with the next message.
                info = self._metadata()
                model = info.get('model') or preset
                context = info.get('context') if runtime.get('loaded') else None  # A guess until connected.
            queue = getattr(self.engine, '_task_queue', None)
            return 200, {'owner': self.owner, 'backend': backend, 'model': model, 'context': context,
                         'loaded': bool(runtime.get('loaded')),
                         'queue_length': len(queue) if isinstance(queue, list) else 0,
                         'permission_default': permissions.get_level(),
                         'conversation_id': client.conversation_id, 'folder': client.folder}
        if method == 'GET' and path == '/v1/changes':
            return 200, self.changes(self.client(arg('client_id')), diffs=arg('diff') != '0')
        if method == 'POST' and path == '/v1/undo':
            return self.undo(data)
        return 404, {'error': 'Unknown operation.'}

    def changes(self, client, diffs=True):
        """Files the conversation's tasks changed, with capped diffs (none when ``diffs`` is False, e.g. for a
        count). SQLite and disk work run outside the host lock."""
        with self.condition:
            cid = client.conversation_id
        if cid is None:
            return {'tasks': []}
        tasks = store.listing('task', conversation_id=cid)
        summaries, _ = file_undo.listing(cid, tasks)
        result = []
        for task in summaries:
            files = [{'path': name, 'state': 'changed', 'diff': _file_diff(cid, task['id'], name) if diffs else None}
                     for name in task['files']]
            seen = set(task['files'])
            for item in task['unavailable']:
                if item['path'] not in seen:
                    seen.add(item['path'])
                    files.append({'path': item['path'], 'state': 'unavailable', 'diff': None})
            if files:
                result.append({'task_id': task['id'], 'objective': task['objective'], 'files': files})
        return {'tasks': result}

    def undo(self, data):
        client = self.client(data.get('client_id'))
        task_id, paths = data.get('task_id'), data.get('paths')
        if not isinstance(task_id, str) or not task_id:
            raise ValueError('Name the task to undo.')
        if not isinstance(paths, list) or not paths or not all(isinstance(p, str) for p in paths):
            raise ValueError('paths must list the files to restore.')
        with self.condition:
            if client.running is not None:
                return 409, {'error': 'Wait for the current answer to finish.'}
            cid = client.conversation_id
        if cid is None:
            raise ValueError('There is nothing to undo in this conversation yet.')
        try:
            outcome = file_undo.restore(cid, task_id, paths)
        except ValueError as exc:  # Engine text is Portuguese.
            raise HttpError(409, _undo_refusal(exc)) from None
        results = []
        for item in outcome['files']:
            if item['status'] == 'restored':
                results.append({'path': item['path'], 'ok': True, 'state': 'restored'})
            else:
                results.append({'path': item['path'], 'ok': False, 'state': item['status'],
                                'error': _UNDO_ERRORS.get(item['status'], _UNDO_ERRORS['error'])})
        return 200, {'results': results}

    @staticmethod
    def _runtime():
        try:
            from tools.inference_backend import runtime_settings
            result = runtime_settings()
            return result if isinstance(result, dict) else {}
        except Exception:
            return {}

    @staticmethod
    def _backend():
        """The chat backend's name and the saved Strata preset (llama.cpp when unreadable)."""
        try:
            from tools.inference_backend import load_config
            config = load_config()
            return config['backend'], config['strata']['preset']
        except Exception:
            return 'llamacpp', None

    @staticmethod
    def _metadata():
        try:
            from tools.inference_backend import metadata
            result = metadata(None)
            return result if isinstance(result, dict) else {}
        except Exception:
            return {}

    def _strata_presets(self, selected):
        """Strata presets shaped like the model library (name doubles as path)."""
        result = self.engine.listar_presets_strata()
        models = [{'name': item['name'], 'path': item['name'], 'backend': 'strata', 'model': item.get('model'),
                   'context': item.get('context'), 'selected': item['name'] == selected}
                  for item in result.get('presets') or []
                  if isinstance(item, dict) and isinstance(item.get('name'), str) and item['name']]
        listing = {'backend': 'strata', 'directory': '', 'models': models, 'errors': []}
        if not result.get('ok'):
            listing['error'] = STRATA_LIST_ERROR
        return listing

    # --- operations --------------------------------------------------------

    def open_session(self, data):
        folder = data.get('folder')
        if not isinstance(folder, str) or not os.path.isabs(folder) or not os.path.isdir(folder):
            raise ValueError('folder must be an existing absolute folder.')
        folder = cli_sessions.normalize(folder)
        cid = None
        if data.get('conversation_id') is not None:
            cid = _conversation(data['conversation_id'])
        elif _bool(data, 'continue'):
            found = cli_sessions.conversations_for(folder)
            cid = found[0]['id'] if found else None
        project = cli_sessions.enclosing_project(folder)
        client = Client(self, _working_folder(cid, folder), cid, home=folder)
        with self.condition:
            self._prune()
            self.clients[client.id] = client
        return {'client_id': client.id, 'conversation_id': cid, 'folder': client.folder,
                'project': {'id': project['id'], 'name': project.get('name', '')} if project else None}

    def cancel_client(self, client, request_id=None):
        """Decline the client's pending approval/menu; cancel the engine task only if this client runs one.

        The engine cancels by conversation, so an idle client sharing a conversation
        must never reach it (that would stop another client's or the desktop's turn).
        The decision is taken under the lock; the engine call happens outside it so
        engine events published meanwhile cannot deadlock against the host lock.
        """
        with self.condition:
            client.channel.decline_all()
            if client.running is None or (request_id is not None and client.running != request_id)                     or client.conversation_id is None:
                return False
            conversation_id, running = client.conversation_id, client.running
        return bool(self.engine.cancelar_modo_autonomo(conversation_id, request_id=running))

    def _watch_request(self, client, request_id):
        """A turn whose client went away is cancelled so it never holds the shared queue."""
        while True:
            with self.condition:
                if client.running != request_id or self.closing:
                    return
            if client.gone():
                self.cancel_client(client, request_id)
                return
            time.sleep(min(0.25, max(0.02, DISCONNECT_GRACE / 4)))

    def ensure_conversation(self, client):
        with self.condition:
            if client.conversation_id is not None:
                return client.conversation_id
        # SQLite work stays outside the host-wide lock; event delivery keeps flowing.
        cid = chats.criar_conversa()
        cli_sessions.bind(cid, client.folder)
        project = cli_sessions.enclosing_project(client.folder)
        if project:
            store.assign(cid, project['id'])
        with self.condition:
            if client.conversation_id is None:
                client.conversation_id = cid
            return client.conversation_id

    def send(self, data):
        client = self.client(data.get('client_id'))
        text = data.get('text', '')
        attachments = data.get('attachments') or []
        if (not isinstance(attachments, list) or len(attachments) > 30
                or any(not isinstance(p, str) or not os.path.isabs(p) or not os.path.isfile(p) for p in attachments)):
            raise ValueError('attachments must be up to 30 existing files given as absolute paths.')
        if not isinstance(text, str) or not (text.strip() or attachments) or len(text) > TEXT_LIMIT:
            raise ValueError(f'Write a message of up to {TEXT_LIMIT} characters.')
        autonomous, deep = _bool(data, 'autonomous'), _bool(data, 'deep')
        permission = permissions.normalize(data.get('permission'))
        if permission not in permissions.LEVELS:
            raise ValueError('permission must be one of: ' + ', '.join(permissions.LEVELS) + '.')
        if autonomous:  # Unattended: an approval nobody answers would only stall the run.
            permission = permissions.autonomous_level(permission)
        thinking = data.get('thinking')
        if thinking is not None and thinking not in {o.get('value') for o in self.engine.obter_opcoes_nivel_thinking()}:
            raise ValueError('That thinking level is not available for the current model.')
        with self.condition:
            if client.running is not None:
                return 409, {'error': 'Wait for the current answer to finish or cancel it.'}
            request_id = uuid.uuid4().hex
            client.running = request_id
        try:
            cid = self.ensure_conversation(client)
        except Exception:
            with self.condition:
                client.running = None
            raise

        def run():
            try:
                result = self.engine._run_desktop_task(
                    cid, text if text.strip() else 'Take a look at this attachment.', attachments, deep, autonomous,
                    ui_request_id=request_id, thinking=thinking, permission_level=permission,
                    channel=client.channel, working_folder=client.folder, origin=self.owner)
                # The task record knows how this request ended (also an early cancel or an
                # internal error, where the core's outcome is still the previous turn's).
                status, reason, ledger = self._request_status(request_id)
                if status is None:
                    outcome = getattr(getattr(self.engine, '_cores', {}).get(cid), '_turn_outcome', None)
                    status = outcome.get('status') if isinstance(outcome, dict) and outcome.get('status') else 'completed'
            except Exception as exc:
                print(f'[local host] request failed: {type(exc).__name__}: {exc}')
                # The detail stays in the engine log: exception text can carry private data.
                status, reason, ledger, result = 'error', '', None, 'The request failed; the engine log has the details.'
            with self.condition:
                client.running = None
                self.deliver(client, 'finished', {'request_id': request_id, 'conversation_id': cid,
                                                  'result': str(result if result is not None else '')[:200000],
                                                  'status': status, 'reason': reason or '', 'ledger': ledger})

        threading.Thread(target=run, name='verna-host-turn', daemon=True).start()
        threading.Thread(target=self._watch_request, args=(client, request_id), name='verna-host-watch',
                         daemon=True).start()
        return 202, {'request_id': request_id, 'conversation_id': cid}

    def _request_status(self, request_id):
        """(final status, incomplete reason, ledger) of the task that ran ``request_id``, else (None, '', None)."""
        statuses = getattr(self.engine, '_request_statuses', None)
        if not isinstance(statuses, dict):
            return None, '', None
        entry = statuses.pop(request_id, None)
        if isinstance(entry, dict):
            status, reason, ledger = entry.get('status'), entry.get('reason') or '', entry.get('ledger')
        else:
            status, reason, ledger = entry, '', None
        return (status, reason, ledger) if status in FINAL_STATUSES else (None, '', None)

    def set_model(self, data):
        backend, preset = self._backend()
        if backend == 'strata':
            return self._set_strata_preset(data, preset)
        if data.get('unload') is True:
            result = self.engine.descarregar_modelo()
            event = {'path': None, 'unloaded': True}
        else:
            path = data.get('path')
            models = self.engine.listar_modelos().get('models', [])
            if not isinstance(path, str) or path not in {m.get('path') for m in models}:
                raise ValueError('Choose a model from the Verna model library.')
            result = self.engine.selecionar_modelo(path)
            event = {'path': path, 'unloaded': False}
        if not result.get('ok'):
            return 409, {'ok': False, 'error': _english_error(result.get('error'), 'Could not change the model.')}
        self.broadcast('model', event)
        return 200, result

    def _set_strata_preset(self, data, selected):
        """/model under Strata: pick a saved preset (as the desktop Settings does) or stop Verna's instance."""
        if data.get('unload') is True:
            ours = bool(self._runtime().get('started_by_verna'))
            result = self.engine.descarregar_modelo()  # inference_backend: stops only an instance Verna started.
            event, extra = {'path': None, 'unloaded': True, 'backend': 'strata'}, {'stopped': ours}
        else:
            path = data.get('path')
            listing = self._strata_presets(selected)
            if listing.get('error'):
                return 409, {'ok': False, 'error': listing['error']}
            if not isinstance(path, str) or path not in {m['path'] for m in listing['models']}:
                raise ValueError(STRATA_PICK)
            # Saves the preset; Strata starts it with the next message (never beside another model).
            result = self.engine.definir_backend('strata', path)
            event, extra = {'path': path, 'unloaded': False, 'backend': 'strata'}, {}
        if not result.get('ok'):
            return 409, {'ok': False, 'error': _english_error(result.get('error'), 'Could not change the Strata preset.')}
        self.broadcast('model', event)
        return 200, {**result, **extra, 'backend': 'strata'}

    def backend_state(self):
        """The chat backend and the saved Strata preset (never URLs, keys or launch state)."""
        try:
            result = self.engine.obter_backend()
        except Exception:
            result = None
        if not isinstance(result, dict) or result.get('backend') not in BACKENDS:
            backend, preset = self._backend()
            return {'backend': backend, 'strata': {'preset': preset, 'installed': None}}
        strata = result.get('strata') if isinstance(result.get('strata'), dict) else {}
        return {'backend': result['backend'],
                'strata': {'preset': strata.get('preset'), 'installed': strata.get('installed')}}

    def backend_presets(self):
        """Saved Strata presets: names, model and context only."""
        try:
            result = self.engine.listar_presets_strata()
        except Exception:
            result = {'ok': False}
        presets = [{'name': item['name'], 'model': item.get('model'), 'context': item.get('context')}
                   for item in (result.get('presets') if isinstance(result, dict) else None) or []
                   if isinstance(item, dict) and isinstance(item.get('name'), str) and item['name']]
        listing = {'presets': presets}
        if not isinstance(result, dict) or not result.get('ok'):
            listing['error'] = STRATA_PRESETS_ERROR
        return listing

    def set_backend(self, data):
        """Switch the chat backend (llama.cpp or Strata, with one of its saved presets)."""
        client = self.client(data.get('client_id'))
        backend, preset = data.get('backend'), data.get('preset')
        if backend not in BACKENDS:
            raise ValueError('backend must be llamacpp or strata.')
        if backend == 'strata' and preset is not None:
            if not isinstance(preset, str) or not preset.strip():
                raise ValueError('Name one of the saved Strata presets.')
            listing = self.backend_presets()
            if listing.get('error'):
                return 409, {'ok': False, 'error': listing['error']}
            if preset not in {item['name'] for item in listing['presets']}:
                raise ValueError('Choose one of the saved Strata presets.')
        elif backend == 'llamacpp':
            preset = None  # Keeps the saved Strata preset.
        with self.condition:
            if client.running is not None:
                return 409, {'ok': False, 'error': 'Wait for the current answer to finish.'}
        result = self.engine.definir_backend(backend, preset)
        if not isinstance(result, dict) or not result.get('ok'):
            error = result.get('error') if isinstance(result, dict) else None
            return 409, {'ok': False, 'error': _english_error(error, 'Could not switch the backend.')}
        saved = result.get('preset')
        self.broadcast('model', {'path': saved if backend == 'strata' else None, 'unloaded': False,
                                 'backend': backend, 'switched': True})
        return 200, {'ok': True, 'backend': backend, 'preset': saved}

    def conversation_action(self, data):
        client = self.client(data.get('client_id'))
        action = data.get('action')
        if action == 'rename':
            cid = _conversation(data['conversation_id']) if data.get('conversation_id') is not None else client.conversation_id
            title = data.get('title')
            if cid is None:
                raise ValueError('There is no conversation to rename yet.')
            if not isinstance(title, str) or not title.strip() or len(title) > 120:
                raise ValueError('title must have 1 to 120 characters.')
            try:
                self.engine.renomear_conversa(cid, title.strip())
            except (ValueError, OSError, RuntimeError) as exc:  # Engine text is Portuguese.
                raise HttpError(400, _english_error(exc, 'Could not rename the conversation.')) from None
            return 200, {'conversation_id': cid, 'title': title.strip()}
        if action not in ('new', 'open'):
            raise ValueError('action must be new, open or rename.')
        cid = folder = None
        if action == 'open':  # SQLite work stays outside the host-wide lock.
            cid = _conversation(data.get('conversation_id'))
            folder = _working_folder(cid, client.home)
        with self.condition:
            if client.running is not None:
                return 409, {'error': 'Wait for the current answer to finish or cancel it.'}
            client.conversation_id = cid  # None: created, bound and assigned on the next message.
            client.folder = folder or client.home
            return 200, {'conversation_id': client.conversation_id, 'folder': client.folder}


STRATA_PICK = 'The active backend is Strata; pick one of its saved presets (type /model to list them).'
STRATA_PRESETS_ERROR = 'The Strata presets could not be listed. Check that Strata is installed, or pick a preset in the desktop Settings.'
BACKENDS = ('llamacpp', 'strata')
STRATA_LIST_ERROR = 'The active backend is Strata and its presets could not be listed; pick a preset in the desktop Settings.'

_ENGINE_REFUSALS = (
    ('Aguarde a geração terminar', 'Wait for the current answer to finish.'),
    ('Aguarde a resposta terminar', 'Wait for the answer to finish before changing skills.'),
    ('não está ativa', 'That skill is not active.'),
    # Strata lifecycle (tools/strata_backend/lifecycle.py), which the desktop shows in Portuguese.
    ('Strata não está rodando', 'Strata is not running. Start a model in the Strata app, or pick a preset: '
                                'verna --setup --strata-preset NAME.'),
    ('Strata já está rodando', 'Strata is already running another model. Stop it in Strata, or pick its preset: '
                               'verna --setup --strata-preset NAME.'),
    ('recusou a chave de API', 'Strata refused the API key. Check it with verna --setup --strata-key -, or restart '
                               'the model in Strata.'),
    ('não ficou pronto a tempo', 'Strata did not become ready in time.'),
    ('foi parado antes de ficar pronto', 'Strata was stopped before it was ready.'),
    ('não conseguiu iniciar o preset', 'Strata could not start the preset.'),
)


_UNDO_ERRORS = {
    'conflict': 'The file changed since the task, so it was left untouched.',
    'unavailable': 'Nothing can be restored at this path.',
    'error': 'Could not restore this file.',
}
_UNDO_REFUSALS = (
    ('Aguarde a tarefa', 'Wait for the task to finish before undoing its changes.'),
    ('Tarefa não encontrada', 'That task was not found in this conversation.'),
    ('Selecione', 'Select the files to restore.'),
    ('não pertence', 'The selection includes a file that does not belong to the task.'),
)


def _undo_refusal(exc):
    text = str(exc)
    return next((message for marker, message in _UNDO_REFUSALS if marker in text), 'Could not undo these changes.')


def _file_diff(conversation_id, task_id, path):
    """Unified diff (stored original -> current file), capped; None for binary, oversized or unreadable files."""
    try:
        original = file_undo.original_bytes(conversation_id, task_id, path)
        target = Path(path)
        if original is not None and len(original) > DIFF_BYTES:
            return None
        if target.exists():
            if not target.is_file():
                return None
            with target.open('rb') as source:
                current = source.read(DIFF_BYTES + 1)  # Never reads a huge file whole.
            if len(current) > DIFF_BYTES:
                return None
        else:
            current = b''
        if b'\0' in current or b'\0' in (original or b''):
            return None
        before = (original or b'').decode('utf-8').splitlines(keepends=True)
        after = current.decode('utf-8').splitlines(keepends=True)
    except (OSError, UnicodeDecodeError, sqlite3.Error):  # One file's diff fails, never the whole route.
        return None
    lines = list(itertools.islice(difflib.unified_diff(before, after, 'before', 'after'), DIFF_LINES + 1))
    shown = [line.rstrip('\r\n') for line in lines[:DIFF_LINES]]
    if len(lines) > DIFF_LINES:
        shown.append('… more lines')
    return '\n'.join(shown)


def _working_folder(conversation_id, home):
    """Where a resumed conversation's tools run: the folder it is bound to, else the terminal's.

    Never binds: conversations the terminal creates are bound when created, so an unbound
    one was made in the desktop and stays an ordinary desktop chat.
    """
    if conversation_id is None:
        return home
    return cli_sessions.folder_for(conversation_id) or home


def _english_error(text, fallback):
    """Known engine refusals in English; anything else keeps the engine's own reason (it may be
    Portuguese) instead of pointing a terminal user at an app they are not using."""
    text = str(text or '').strip()
    for marker, message in _ENGINE_REFUSALS:
        if marker in text:
            return message
    return f'{fallback} {text[:300]}' if text else f'{fallback} The engine log has details.'


def _peer_closed(sock):
    """True when the client hung up (readable socket with EOF). Never consumes data."""
    try:
        readable, _, _ = select.select([sock], [], [], 0)
        if not readable:
            return False
        return sock.recv(1, socket.MSG_PEEK) == b''
    except (OSError, ValueError):
        return True
