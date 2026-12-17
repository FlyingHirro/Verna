"""Strata's side of tools.inference_backend: the same surface as the llama.cpp factory."""
import atexit
import threading
import weakref

import httpx

from tools.llamacpp_backend.settings import GENERATION_DEFAULTS
from .client import StrataClient
from .lifecycle import Lifecycle

_lifecycle = Lifecycle()
_clients = weakref.WeakSet()
# Until the first connection there is no runtime to read; these keep prompt budgeting sane.
_DEFAULT_CONTEXT = 32768


class _Closer:
    def __init__(self, owner):
        self.owner = owner

    def close(self):
        self.owner.cancelled.set()
        with self.owner.active_lock:
            if self.owner.active:
                self.owner.active.close()


class StrataManagedClient:
    """Scoped chat through the current Strata connection; mirrors llamacpp ManagedClient."""

    def __init__(self, lifecycle, timeout, client_kwargs=None):
        self.lifecycle, self.timeout = lifecycle, timeout
        self.client_kwargs = client_kwargs or {}
        self.cancelled = threading.Event()
        self.active_lock = threading.Lock()
        self.active = None
        self.config = {}
        self._client = _Closer(self)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self._client.close()

    def check(self):
        if self.cancelled.is_set():
            raise TimeoutError('Scoped backend request cancelled')

    def _request(self, connection, kwargs):
        runtime = connection['runtime']
        options = dict(kwargs.get('options') or {})
        options['num_ctx'] = runtime['context']  # Strata's preset owns the context size.
        options.pop('draft_num_predict', None)    # ...and its drafter.
        request = {**kwargs, 'model': runtime['server_alias'], 'options': options}
        # The caller chose `think` from metadata, which is a guess until the first connection:
        # a value this model does not accept falls back to the model's own default.
        think, values = request.get('think'), runtime['thinking_values']
        accepted = think in values or (think is True and 'medium' in values)
        if think is not None and not accepted:
            from tools.inference_support import default_thinking
            request['think'] = default_thinking(values, runtime['thinking_default'])
        return request

    def _call(self, kwargs):
        for attempt in (1, 2):
            connection = self.lifecycle.connection(self.check)
            _remember_runtime(self.lifecycle, connection['runtime'])
            client = StrataClient(connection['url'], connection['runtime'], api_key=connection['api_key'],
                                  timeout=self.timeout, **self.client_kwargs)
            started = False
            with self.active_lock:
                self.active = client
            try:
                self.check()
                request = self._request(connection, kwargs)
                if request.get('stream'):
                    stream = client.chat(**request)
                    try:
                        for response in stream:
                            started = True
                            self.check()
                            yield response
                    finally:
                        stream.close()
                else:
                    yield client.chat(**request)
                return
            except httpx.HTTPStatusError as exc:
                # A restarted Strata can come back with a new key: reconnect (re-reading it) once.
                if exc.response.status_code != 401 or started or attempt == 2:
                    raise
                self.lifecycle.invalidate()
            except httpx.TransportError:
                # The server went away (stopped from the Strata app?): find or start it again next time.
                # A cancelled reply closes our own connection mid-read; the server is still
                # there, and rediscovering it cost two CLI launches on the next message.
                if not self.cancelled.is_set():
                    self.lifecycle.invalidate()
                raise
            finally:
                with self.active_lock:
                    self.active = None
                client.close()

    def chat(self, **kwargs):
        if kwargs.get('stream'):
            return self._call(kwargs)
        iterator = self._call(kwargs)
        try:
            return next(iterator)
        finally:
            iterator.close()

    def show(self, model):
        connection = self.lifecycle.connection(self.check)
        with StrataClient(connection['url'], connection['runtime'], api_key=connection['api_key'],
                          timeout=self.timeout, **self.client_kwargs) as client:
            return client.show(connection['runtime']['server_alias'])

    def embed(self, model, input, **kwargs):
        # Embeddings always use the llama.cpp embedding runtime (see the design doc).
        from tools.llamacpp_backend.factory import create_client
        with create_client(self.timeout, self.client_kwargs) as client:
            return client.embed(model, input, **kwargs)

    def generate(self, **kwargs):
        raise ValueError('Use chat() para gerar com o template do modelo.')


def create_client(timeout, client_kwargs=None):
    client = StrataManagedClient(_lifecycle, timeout, client_kwargs)
    _clients.add(client)
    return client


def _saved_num_predict():
    """The output budget saved in Settings (shared with llama.cpp); default if unreadable."""
    try:
        from tools.llamacpp_backend.factory import configuration
        value = (configuration().get('generation') or {}).get('num_predict')
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
    except Exception:  # A broken llama.cpp config must not break Strata chat.
        pass
    return GENERATION_DEFAULTS['num_predict']


_REMEMBERED_FIELDS = ('context', 'thinking_values', 'thinking_default', 'server_alias')
# What a preset that never connected may borrow from the last one: the thinking levels
# (presets usually differ only in context, not model), never the context or alias.
_BORROWED_FIELDS = ('thinking_values', 'thinking_default')
_remembered = {}


def _remembered_path():
    from tools.toolkit_support import DATA_DIR
    return DATA_DIR / 'strata-runtime.json'


def _preset_of(lifecycle):
    try:
        return lifecycle._settings().get('preset')
    except Exception:
        return None


def _store():
    """{'presets': {name: runtime facts}, 'last': name}, loaded once from the data folder."""
    store = _remembered.get('store')
    if store is None:
        try:
            import json
            data = json.loads(_remembered_path().read_text(encoding='utf-8'))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        if 'presets' not in data and isinstance(data.get('context'), int):
            # Older versions kept only the last preset's entry.
            name = data.pop('preset', None)
            data = {'presets': {str(name): data}, 'last': str(name)}
        presets = data.get('presets')
        store = {'presets': presets if isinstance(presets, dict) else {}, 'last': data.get('last')}
        _remembered['store'] = store
    return store


def _remember_runtime(lifecycle, runtime):
    """Keep each connected preset's context and thinking options.

    Before the first connection of a session metadata() had only a 32k guess,
    and the first turn pruned (permanently compacted) long conversations to
    it; the next request then differed, so the prompt cache missed too.
    """
    entry = {key: runtime.get(key) for key in _REMEMBERED_FIELDS if key in runtime}
    if not isinstance(entry.get('context'), int):
        return
    store, name = _store(), str(_preset_of(lifecycle))
    if store['presets'].get(name) == entry and store['last'] == name:
        return
    store['presets'][name], store['last'] = entry, name
    try:
        import json
        path = _remembered_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(store), encoding='utf-8')
    except (OSError, TypeError, ValueError):
        pass


def _last_runtime():
    store = _store()
    entry = store['presets'].get(str(_preset_of(_lifecycle)))
    if isinstance(entry, dict) and isinstance(entry.get('context'), int):
        return entry
    last = store['presets'].get(store['last'])
    if isinstance(last, dict) and isinstance(last.get('thinking_values'), list) and last['thinking_values']:
        return {key: last[key] for key in _BORROWED_FIELDS if key in last}
    return {}


def metadata(model=None):
    connection = _lifecycle.current()
    runtime = (connection or {}).get('runtime') or _last_runtime()
    values = runtime.get('thinking_values', [False, True])
    return {'thinking_values': values,
            'thinking_default': runtime.get('thinking_default', True if True in values else values[-1]),
            'context': runtime.get('context', _DEFAULT_CONTEXT), 'provider': 'strata', 'draft_tokens': 0,
            'model': runtime.get('server_alias', ''), 'model_path': runtime.get('model_path'),
            'transport': 'strata', 'generation': {'num_predict': _saved_num_predict()}}


def runtime_loaded():
    return _lifecycle.current() is not None


def runtime_settings():
    return {'backend': 'strata', 'loaded': runtime_loaded(), **_lifecycle.state()}


def busy():
    """A reply is being generated, or a first message is still finding/starting Strata."""
    return _lifecycle.connecting() or any(
        not client.cancelled.is_set() and client.active is not None for client in list(_clients))


def unload_model():
    _lifecycle.stop_if_ours()
    return runtime_settings()


def shutdown():
    for client in list(_clients):
        client._client.close()
    _lifecycle.stop_if_ours()


atexit.register(shutdown)
