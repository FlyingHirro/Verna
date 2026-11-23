"""Find the live Verna local host, or become one, and connect to it."""
import time
from pathlib import Path

from App.cli.client import HostClient, HostError, HostLost
from App.local_host import REGISTRATION, LocalHost, read_registration

MAX_TRIES = 3
RETRY_DELAY = 0.3
WAIT_BOUND = 45.0   # Seconds to wait for a closing or unresponsive owner to go away.
WAIT_DELAY = 0.5


class RetryDiscovery(RuntimeError):
    """Another process registered a host first; discover it instead."""


class Connection:
    """A terminal's link to a host: ``owner`` is 'desktop' or 'cli'; ``owned`` holds the
    (engine, host) pair when this process runs the engine itself, else None."""

    def __init__(self, client: HostClient, owner: str, owned=None, folder: str | None = None):
        self.client = client
        self.owner = owner
        self.owned = owned
        self.folder = folder
        self._closed = False

    def close(self):
        """Stop reading events. An owner then tells its clients and stops serving, stops the
        engine (releasing llama-server and the GPU slot) and removes its registration last,
        so a terminal started meanwhile attaches or waits instead of hitting the GPU lock."""
        if self._closed:
            return
        self._closed = True
        self.client.close_events()
        if self.owned:
            engine, host = self.owned
            try:
                host.stop(unregister=False)
            finally:
                try:
                    engine._stop()
                finally:
                    host.unregister()


def start_owned_host(registration: Path = REGISTRATION):
    """Start a headless engine and a CLI-owned host registered at ``registration``.

    Raises ``RetryDiscovery`` (after stopping what it started) when another live host
    holds the registration.
    """
    if read_registration(registration):
        raise RetryDiscovery('Another Verna engine is registered.')
    from App.engine import VernaEngine  # Lazy: heavy, and only needed when this terminal owns the engine.
    engine = VernaEngine(headless=True)
    engine._start_headless()
    host = None
    try:
        host = LocalHost(engine, 'cli', registration)
        host.start()
        if not host.register():
            raise RetryDiscovery('Another Verna engine registered first.')
    except BaseException:
        try:
            if host is not None:
                host.stop()
        finally:
            engine._stop()
        raise
    return engine, host


def _attach(registration):
    record = read_registration(registration)
    if not record or not isinstance(record.get('port'), int) or not isinstance(record.get('token'), str):
        return None
    client = HostClient(f"http://127.0.0.1:{record['port']}", record['token'])
    try:
        health = client.health()
    except (HostLost, HostError):
        return None
    if record.get('instance') and health.get('instance') != record['instance']:
        return None
    return client, health.get('owner') or record.get('owner')


def connect(folder: str, *, registration: Path = REGISTRATION, start_owned=start_owned_host,
            on_wait=None) -> Connection:
    """Attach to the live registered host, or start one in this process and attach to it.

    ``folder`` is only kept on the Connection; the caller opens the session (and must
    open ``client.events()`` straight after, see HostClient). While a registered owner is
    closing (or its host does not answer) this waits, up to WAIT_BOUND seconds, for the
    registration to go away, calling ``on_wait()`` once, then takes over or attaches.
    """
    deadline = time.monotonic() + WAIT_BOUND
    races = 0
    waited = False
    while True:
        record = read_registration(registration)
        if record is None:
            try:
                engine, host = start_owned(registration)
            except RetryDiscovery:
                races += 1
                if races >= MAX_TRIES and read_registration(registration) is None:
                    break
                time.sleep(RETRY_DELAY * races)
                continue
            client = HostClient(f'http://127.0.0.1:{host.port}', host.token)
            return Connection(client, 'cli', (engine, host), folder)
        if not record.get('closing'):
            found = _attach(registration)
            if found:
                client, owner = found
                return Connection(client, owner, None, folder)
        if not waited and on_wait is not None:
            waited = True
            try:
                on_wait()
            except Exception:
                pass
        if time.monotonic() >= deadline:
            break
        time.sleep(WAIT_DELAY)
    raise HostLost('Could not reach the running Verna engine, and could not start one. '
                   'Close Verna and try again.')
