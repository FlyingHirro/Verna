"""Find, start and stop the Strata server Verna talks to.

Order: a manual address from the settings, else a running `strata launch` instance
(the chosen preset, or any ready one when no preset is chosen), else start the preset.
Verna only ever stops an instance it started itself.
"""
import re
import threading
import time
from urllib.parse import urlsplit

import httpx

from . import cli
from .cli import StrataError
from .client import descriptor

NOT_RUNNING = 'Strata não está rodando. Inicie um modelo no app Strata ou escolha um preset nas Configurações.'
WRONG_KEY = 'O Strata recusou a chave de API. Confira a chave nas Configurações ou reinicie o modelo no Strata.'
LOOPBACK = ('127.0.0.1', 'localhost', '::1')


def preset_slug(name):
    """Strata's profile id for a preset name (strata_cli/launch/settings.py: slug)."""
    text = re.sub(r'-{2,}', '-', re.sub(r'[^a-z0-9_-]+', '-', name.lower())).strip('-_') or 'launch'
    if not text[0].isalpha():
        text = 'l' + text
    return text[:48]


def _base_url(url):
    url = url.rstrip('/')
    return url[:-3] if url.endswith('/v1') else url


def _loopback(url):
    parsed = urlsplit(url)
    if parsed.scheme != 'http' or parsed.hostname not in LOOPBACK:
        raise StrataError(f'O Verna só conversa com o Strata neste computador (127.0.0.1); recebeu {url}.')
    return url


class _Unauthorized(Exception):
    pass


class Lifecycle:
    def __init__(self, config_reader=None, http_factory=None, sleep=time.sleep):
        if config_reader is None:
            from tools.inference_backend import load_config as config_reader
        self._config_reader = config_reader
        self._http_factory = http_factory or (lambda: httpx.Client(timeout=httpx.Timeout(10, connect=2)))
        self._sleep = sleep
        self._lock = threading.RLock()
        self._connection = None
        self._started = None  # preset name Verna launched, kept across invalidate() so exit can stop it
        self._state = {'state': 'stopped', 'error': None}

    def _settings(self):
        return self._config_reader()['strata']

    # --- discovery ------------------------------------------------------------

    def _probe(self, url, key):
        headers = {'Authorization': f'Bearer {key}'} if key else {}
        with self._http_factory() as http:
            models = http.get(f'{url}/v1/models', headers=headers)
            if models.status_code == 401:
                raise _Unauthorized()
            models.raise_for_status()
            listing = models.json()
            if not listing.get('data'):
                raise httpx.TransportError('Strata has no model loaded yet')
            props = http.get(f'{url}/props', headers=headers)
            props.raise_for_status()
            return descriptor(url, props.json(), listing)

    def _ready(self, url, key, preset, settings, check, deadline, waiting=None):
        """Probe until the server answers; re-read the key once if it is refused."""
        reread = False
        while True:
            check()
            try:
                return self._probe(url, key), key
            except _Unauthorized:
                fresh = None if reread or settings['url'] else cli.show_key(preset, settings['cli'])
                reread = True
                if not fresh or fresh == key:
                    raise StrataError(WRONG_KEY)
                key = fresh
                continue
            except (httpx.HTTPError, ValueError, KeyError):
                if waiting is not None and not waiting.is_alive() and waiting.error:
                    raise waiting.error
                if time.monotonic() > deadline:
                    raise StrataError('O Strata não ficou pronto a tempo.')
            self._sleep(1)

    def _pick(self, rows, preset):
        if preset:
            slug = preset_slug(preset)
            return next((row for row in rows if row.get('name') == slug), None)
        return next((row for row in rows if row.get('state') == 'ready'), None)

    def connection(self, check=lambda: None, start_timeout=900):
        with self._lock:
            if self._connection is not None:
                return self._connection
            settings = self._settings()
            preset = settings['preset']
            deadline = time.monotonic() + start_timeout
            try:
                if settings['url']:
                    url = _loopback(_base_url(settings['url']))
                    runtime, key = self._ready(url, settings['api_key'], None, settings, check, time.monotonic() + 10)
                    return self._remember(url, key, runtime, False)
                row = self._pick(cli.running(settings['cli']), preset)
                if row is not None:
                    url = _loopback(_base_url(row['url']))
                    self._state = {'state': 'starting', 'error': None}
                    runtime, key = self._ready(url, cli.show_key(preset, settings['cli']), preset, settings, check, deadline)
                    return self._remember(url, key, runtime, False)
                if not preset:
                    raise StrataError(NOT_RUNNING)
                return self._launch(preset, settings, check, deadline, start_timeout)
            except StrataError as exc:
                self._state = {'state': 'error', 'error': str(exc)}
                raise

    def _launch(self, preset, settings, check, deadline, start_timeout):
        self._state = {'state': 'starting', 'error': None}
        launch = _Launch(preset, settings['cli'], start_timeout, on_started=self._mark_started)
        launch.start()
        while launch.is_alive():
            check()  # Cancelling stops the wait; a launch already under way finishes and is stopped on exit.
            launch.join(1)
        if launch.error:
            raise launch.error
        result = launch.result or {}
        if result.get('serving') is False:
            raise StrataError(str(result.get('message') or 'O Strata não conseguiu iniciar o preset.'))
        urls = [_base_url(u) for u in result.get('urls') or []]
        url = _loopback(next((u for u in urls if urlsplit(u).hostname in LOOPBACK), None) or
                        (urls[0] if urls else 'http://127.0.0.1:8080'))
        ours = not result.get('reused')
        runtime, key = self._ready(url, cli.show_key(preset, settings['cli']), preset, settings, check, deadline)
        return self._remember(url, key, runtime, ours)

    def _mark_started(self, preset):
        # Called from the launch thread while connection() may hold _lock waiting for it:
        # taking the lock here would deadlock. A single attribute store is atomic.
        self._started = preset

    def _remember(self, url, key, runtime, ours):
        self._connection = {'url': url, 'api_key': key, 'runtime': runtime, 'started_by_verna': ours}
        self._state = {'state': 'ready', 'error': None}
        return self._connection

    # --- control --------------------------------------------------------------

    def current(self):
        with self._lock:
            return self._connection

    def invalidate(self):
        with self._lock:
            self._connection = None
            if self._state['state'] == 'ready':
                self._state = {'state': 'stopped', 'error': None}

    def stop_if_ours(self):
        with self._lock:
            preset, self._started = self._started, None
            self._connection = None
            self._state = {'state': 'stopped', 'error': None}
        if preset:
            cli.run_json(['launch', '--stop', '--preset', preset], 120, self._settings()['cli'])

    def state(self):
        with self._lock:
            connection = self._connection or {}
            runtime = connection.get('runtime') or {}
            return {**self._state, 'url': connection.get('url'), 'model': runtime.get('server_alias'),
                    'started_by_verna': bool(connection.get('started_by_verna') or self._started)}


class _Launch(threading.Thread):
    """Runs `strata launch` off the caller's thread, so a cancelled wait never orphans the instance."""
    def __init__(self, preset, configured, timeout, on_started=lambda preset: None):
        super().__init__(name='verna-strata-launch', daemon=True)
        self.preset, self.configured, self.timeout, self.on_started = preset, configured, timeout, on_started
        self.result = self.error = None

    def run(self):
        try:
            self.result = cli.run_json(['launch', '--preset', self.preset, '--no-tui', '--yes'],
                                       self.timeout, self.configured)
        except StrataError as exc:
            self.error = exc
            return
        if self.result.get('serving') is not False and not self.result.get('reused'):
            self.on_started(self.preset)
