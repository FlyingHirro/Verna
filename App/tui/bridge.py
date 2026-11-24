"""Runs Session turns off the UI thread and hands their events to the app as Textual messages.

``Session.run_turn`` blocks and calls its callbacks on the calling thread, so each turn runs
on its own daemon thread. ``post_message`` is thread-safe; events reach the app in order.
Approvals and menus block that thread until the app calls the request's ``reply`` (or the
turn is cancelled, which answers 'no' / None).

The UI thread owns the turn boundary: the runner stays ``busy`` after its thread ends until the
app has handled ``TurnFinished`` and called ``finish()``, so no new turn can start (and be
closed by the old turn's ``TurnFinished``) in between.
"""
import threading
import time
from typing import Callable

from textual.message import Message

from App.cli.client import HostLost
from App.cli.session_types import TurnResult

MODE_FLAGS = {  # mode -> (autonomous, per-turn permission)
    'chat': (False, None),
    'auto': (True, None),
    'plan': (False, 'read_only'),
}


class TurnEvent(Message):
    """One host event of the running turn: the wire envelope ``{'seq', 'kind', 'data'}``."""

    def __init__(self, event: dict):
        super().__init__()
        self.event = event


class ConfirmRequest(Message):
    """The turn waits for an approval; call ``reply('yes' | 'conversation' | 'no')`` once."""

    def __init__(self, data: dict, reply: Callable[[str], None]):
        super().__init__()
        self.data = data
        self.reply = reply


class MenuRequest(Message):
    """The turn waits for a menu choice; call ``reply(choice)`` once (None cancels)."""

    def __init__(self, data: dict, reply: Callable[[str | None], None]):
        super().__init__()
        self.data = data
        self.reply = reply


class RequestExpired(Message):
    """The host closed approval/menu ``request_id`` before it was answered (posted from the
    Session's reader thread through ``Session.on_expired``)."""

    def __init__(self, request_id):
        super().__init__()
        self.request_id = request_id


class TurnFinished(Message):
    def __init__(self, result: TurnResult):
        super().__init__()
        self.result = result


class _Pending:
    """An open approval/menu: the first answer (reply, cancel or close) wins."""

    def __init__(self, default):
        self.default = default
        self.value = default
        self._done = threading.Event()
        self._lock = threading.Lock()

    def answer(self, value) -> None:
        with self._lock:
            if self._done.is_set():
                return
            self.value = value
            self._done.set()

    def wait(self):
        self._done.wait()
        return self.value


CANCEL_RETRY_SECONDS = 2.0  # A cancel before run_turn registered its turn is retried this long.


class TurnRunner:
    """One turn at a time on ``session``, reported to ``app`` with the messages above."""

    def __init__(self, app, session):
        self.app = app
        self.session = session
        self._thread = None
        self._busy = False
        self._lock = threading.Lock()
        self._pending = set()

    @property
    def busy(self) -> bool:
        return self._busy

    def start(self, text: str, *, attachments=(), mode: str = 'chat', deep: bool = False) -> None:
        autonomous, permission = MODE_FLAGS.get(mode, MODE_FLAGS['chat'])
        with self._lock:
            if self._busy:
                raise RuntimeError('A turn is already running.')
            self._busy = True
        if deep:
            self.session.deep_next = True
        self._thread = threading.Thread(
            target=self._run, args=(text, tuple(attachments), autonomous, permission),
            name='verna-tui-turn', daemon=True)
        self._thread.start()

    def finish(self) -> None:
        """UI thread, after handling ``TurnFinished``: the turn is over, a new one may start."""
        with self._lock:
            self._busy = False

    def cancel(self) -> None:
        """Interrupt the turn (a second call gives up waiting); an open approval/menu is
        answered 'no' / None so the turn thread can wind down. Blocks briefly: call it off
        the UI thread. Pressed before ``run_turn`` registered its turn (``Session.cancel``
        returns False), the cancel is retried for up to ``CANCEL_RETRY_SECONDS``."""
        if not self._busy:
            return
        end = time.monotonic() + CANCEL_RETRY_SECONDS
        thread = self._thread
        while True:
            try:
                if self.session.cancel() is not False:
                    break
            except Exception:
                break
            if not self._busy or thread is None or not thread.is_alive() or time.monotonic() >= end:
                break
            time.sleep(0.02)
        self._close_pending()

    def join(self, timeout=None) -> None:
        thread = self._thread
        if thread is not None:
            thread.join(timeout)

    # --- turn thread ---------------------------------------------------------

    def _run(self, text, attachments, autonomous, permission):
        try:
            result = self.session.run_turn(
                text, attachments=attachments, autonomous=autonomous, permission=permission,
                on_event=self._on_event, on_confirm=self._on_confirm, on_menu=self._on_menu)
        except HostLost:
            result = TurnResult('', 'interrupted')
        except Exception as exc:  # Never let a turn error kill the app.
            result = TurnResult(f'{type(exc).__name__}: {exc}', 'error')
        if not isinstance(result, TurnResult):
            result = TurnResult('', 'error')
        self._close_pending()
        if not self.app.post_message(TurnFinished(result)):
            self.finish()  # The app is closing: nobody will acknowledge it.

    def _on_event(self, event):
        self.app.post_message(TurnEvent(event))

    def _ask(self, message_class, data, default):
        pending = _Pending(default)
        with self._lock:
            self._pending.add(pending)
        try:
            if not self.app.post_message(message_class(data, pending.answer)):
                return default  # The app is closing.
            return pending.wait()
        finally:
            with self._lock:
                self._pending.discard(pending)

    def _on_confirm(self, data):
        return self._ask(ConfirmRequest, data, 'no')

    def _on_menu(self, data):
        return self._ask(MenuRequest, data, None)

    def _close_pending(self):
        with self._lock:
            pending = list(self._pending)
        for item in pending:
            item.answer(item.default)
