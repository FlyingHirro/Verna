"""HTTP client for the Verna local host (see App/local_host.py)."""
import json
import socket
import threading
from typing import Iterator

import requests

from App.local_host import HEARTBEAT

TIMEOUT = 10
MODEL_TIMEOUT = 600  # POST /v1/model loads llama-server synchronously; big models take minutes.
STREAM_TIMEOUT = (TIMEOUT, 2 * HEARTBEAT + 5)  # Several missed heartbeats mean the host hung.


class HostLost(RuntimeError):
    """The host stopped answering, closed the connection or is shutting down."""


class HostError(RuntimeError):
    """The host answered with a non-2xx status; the message is the host's ``error`` text."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def _session():
    session = requests.Session()
    session.trust_env = False  # Never route loopback traffic (and the token) through a proxy.
    return session


def _socket_of(response):
    try:
        return response.raw._fp.fp.raw._sock  # urllib3 -> http.client -> SocketIO -> socket
    except AttributeError:
        return None


class HostClient:
    """One terminal's connection to a local host.

    Call ``open_session`` first; it stores ``client_id``. Then open ``events()`` right
    away and keep it open for as long as the session lives: the host treats a client
    without an open event stream for ``DISCONNECT_GRACE`` (10 s) as gone, declines its
    approvals and cancels its running turn. ``close_events()`` ends a stream that
    another thread is reading, safely (it shuts the socket down instead of closing the
    response, which can deadlock on Windows).

    Every call except the stream, model load/unload and backend switches (600 s) uses a 10 s timeout. Connection failures raise
    ``HostLost``; non-2xx answers raise ``HostError`` (503, the host closing, raises
    ``HostLost``). ``tools()`` and ``conversations()`` return lists; the other calls
    return the host's JSON object.
    """

    def __init__(self, base_url: str, token: str):
        self.base_url = base_url.rstrip('/')
        self.token = token
        self.client_id = None
        self.conversation_id = None
        self.folder = None
        self.project = None
        self.last_seq = 0
        self._lock = threading.Lock()
        self._streams = set()
        self._generation = 0

    # --- transport ---------------------------------------------------------

    def _headers(self):
        return {'Authorization': 'Bearer ' + self.token}

    @staticmethod
    def _check(response):
        if 200 <= response.status_code < 300:
            try:
                return response.json()
            except ValueError:
                raise HostLost('The Verna engine sent an unreadable answer.') from None
        try:
            message = response.json().get('error')
        except (ValueError, AttributeError):
            message = None
        message = str(message or response.text[:500] or f'HTTP {response.status_code}')
        if response.status_code == 503:
            raise HostLost(message)
        raise HostError(message, response.status_code)

    def _request(self, method, path, data=None, params=None, timeout=TIMEOUT):
        try:
            with _session() as session:
                response = session.request(method, self.base_url + path, json=data, params=params,
                                           headers=self._headers(), timeout=timeout)
                return self._check(response)
        except requests.RequestException as exc:
            raise HostLost(f'Lost the connection to the Verna engine ({type(exc).__name__}).') from None

    def _client_id(self):
        if not self.client_id:
            raise RuntimeError('Open a session first.')
        return self.client_id

    def _post(self, path, **data):
        return self._request('POST', path, {'client_id': self._client_id(), **data})

    # --- session -----------------------------------------------------------

    def health(self) -> dict:
        return self._request('GET', '/v1/health')

    def open_session(self, folder: str, conversation_id: int | None = None, continue_latest: bool = False) -> dict:
        data = {'folder': folder, 'continue': bool(continue_latest)}
        if conversation_id is not None:
            data['conversation_id'] = conversation_id
        result = self._request('POST', '/v1/session', data)
        self.client_id = result['client_id']
        self.conversation_id = result.get('conversation_id')
        self.folder = result.get('folder')
        self.project = result.get('project')
        self.last_seq = 0
        return result

    def send(self, text: str, *, attachments=(), autonomous=False, deep=False, thinking=None, permission: str) -> str:
        result = self._post('/v1/message', text=text, attachments=list(attachments), autonomous=bool(autonomous),
                            deep=bool(deep), thinking=thinking, permission=permission)
        self.conversation_id = result.get('conversation_id', self.conversation_id)
        return result['request_id']

    def cancel(self):
        return self._post('/v1/cancel')

    def confirm(self, id, answer: str):
        return self._post('/v1/confirm', id=id, answer=answer)

    def menu(self, id, value: str | None):
        return self._post('/v1/menu', id=id, value=value)

    # --- engine ------------------------------------------------------------

    def models(self):
        return self._request('GET', '/v1/models')

    def set_model(self, path: str):
        return self._request('POST', '/v1/model', {'path': path}, timeout=MODEL_TIMEOUT)

    def unload_model(self):
        return self._request('POST', '/v1/model', {'unload': True}, timeout=MODEL_TIMEOUT)

    def backend(self):
        """The chat backend ('llamacpp' or 'strata') and the saved Strata preset."""
        return self._request('GET', '/v1/backend')

    def backend_presets(self):
        return self._request('GET', '/v1/backend/presets')

    def set_backend(self, backend: str, preset: str | None = None):
        """Switch the chat backend; it can stop one server and wait for the other (600 s)."""
        return self._request('POST', '/v1/backend', {'client_id': self._client_id(), 'backend': backend,
                                                     'preset': preset}, timeout=MODEL_TIMEOUT)

    def thinking(self):
        return self._request('GET', '/v1/thinking')

    def tools(self):
        return self._request('GET', '/v1/tools')['tools']

    def skills(self):
        return self._request('GET', '/v1/skills', params={'client_id': self._client_id()})

    def set_skill(self, name, active: bool):
        return self._post('/v1/skill', name=name, active=bool(active))

    def conversations(self, folder):
        return self._request('GET', '/v1/conversations', params={'folder': folder})['conversations']

    def history(self, conversation_id, offset=None):
        params = {'conversation_id': conversation_id}
        if offset is not None:
            params['offset'] = offset
        return self._request('GET', '/v1/history', params=params)

    def conversation(self, action, **kw):
        result = self._post('/v1/conversation', action=action, **kw)
        if action in ('new', 'open'):
            self.conversation_id = result.get('conversation_id')
            self.folder = result.get('folder', self.folder)  # Where this conversation's tools run.
        return result

    def changes(self, diffs: bool = True) -> dict:
        """Files this conversation's tasks changed; ``diffs=False`` leaves every diff out (cheap, for counts)."""
        params = {'client_id': self._client_id()}
        if not diffs:
            params['diff'] = '0'
        return self._request('GET', '/v1/changes', params=params)

    def undo(self, task_id: str, paths: list[str]) -> dict:
        return self._post('/v1/undo', task_id=task_id, paths=list(paths))

    def state(self):
        return self._request('GET', '/v1/state', params={'client_id': self._client_id()})

    # --- events ------------------------------------------------------------

    def events(self, after: int = 0) -> Iterator[dict]:
        """Yield this client's events (pings skipped) from sequence ``after``.

        Raises ``HostLost`` when the connection fails or the host ends the stream;
        ends quietly when ``close_events()`` stopped it.
        """
        client_id = self._client_id()
        with self._lock:
            generation = self._generation
        session = _session()
        try:
            response = session.get(self.base_url + '/v1/events', params={'client_id': client_id, 'after': after},
                                   headers=self._headers(), stream=True, timeout=STREAM_TIMEOUT)
        except requests.RequestException as exc:
            session.close()
            raise HostLost(f'Lost the connection to the Verna engine ({type(exc).__name__}).') from None
        sock = _socket_of(response)
        with self._lock:
            if sock is not None:
                self._streams.add(sock)
            stopped = generation != self._generation
        try:
            if stopped:
                return
            if response.status_code != 200:
                self._check(response)
            lines = response.iter_lines()
            while True:
                try:
                    line = next(lines)
                except StopIteration:
                    break
                except Exception:  # Socket shut down or reset; read below what that meant.
                    break
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict) or event.get('kind') == 'ping':
                    continue
                if isinstance(event.get('seq'), int):
                    self.last_seq = event['seq']
                yield event
            with self._lock:
                stopped = generation != self._generation
            if not stopped:
                raise HostLost('The Verna engine closed the connection.')
        finally:
            with self._lock:
                self._streams.discard(sock)
            # Safe here: this is the reading thread, or the socket is already shut down.
            response.close()
            session.close()

    def close_events(self):
        """End every open event stream, including one another thread is blocked reading."""
        with self._lock:
            self._generation += 1
            streams = list(self._streams)
        for sock in streams:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
