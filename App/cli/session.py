"""One terminal session on a Verna host: its host session, its event stream and its turns."""
import os
import queue
import threading
import time
from collections import deque
from pathlib import Path

from App.cli import commands
from App.cli.client import HostError, HostLost
from App.cli.session_types import TurnResult
from tools import permissions

POLL = 0.2  # Seconds; short waits keep Ctrl+C responsive on Windows.
CANCEL_GRACE = 15.0  # Seconds to wait for the host to finish a cancelled turn before giving up on it.
IDLE_LIMIT = 200  # Events kept between turns for take_idle_events().
# A dropped stream is reopened from the last event seen for this long, inside the host's
# 10 s DISCONNECT_GRACE: past that the host counts this client as gone and cancels its turn.
RESUME_WINDOW = 7.0
RESUME_PAUSE = 0.5
_END = object()  # The event stream ended quietly (close_events).


class _Turn:
    """Cancel bookkeeping of the running turn, shared by ``run_turn`` and ``cancel()``."""

    def __init__(self):
        self.request_id = None   # Set once the host accepted the message.
        self.requests = 0        # Cancel requests (Ctrl+C or cancel()) so far.
        self.host_cancelled = False
        self.deadline = None     # Stop waiting after this (monotonic) once cancelled on the host.
        self.give_up = False     # Stop waiting now.
        self.lost = False        # The host was unreachable while cancelling.


class ModelChoiceError(ValueError):
    """``--model`` matched no model, or several."""


def _same_path(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def resolve_model(spec: str, models: list) -> str:
    """Return the library path that ``spec`` names.

    ``spec`` is an exact path, else a case-insensitive file stem, file name or model
    ``name``. No match or several matches raise ``ModelChoiceError`` listing candidates.
    """
    spec = str(spec or '').strip()
    paths = [m['path'] for m in models if isinstance(m, dict) and isinstance(m.get('path'), str)]
    if not spec:
        raise ModelChoiceError('Name a model.')
    for path in paths:
        if _same_path(spec, path):
            return path
    key = spec.casefold()
    matches = []
    for model in models:
        path = model.get('path') if isinstance(model, dict) else None
        if not isinstance(path, str) or path in matches:
            continue
        names = {commands.model_stem(path).casefold(), commands.model_basename(path).casefold(),
                 str(model.get('name') or '').casefold()}
        if key in names:
            matches.append(path)
    if len(matches) == 1:
        return matches[0]

    def listing(items):
        return ', '.join(Path(p).name for p in items)

    if matches:
        raise ModelChoiceError(f"'{spec}' matches several models: {listing(matches)}. "
                               'Use the file name or the full path.')
    if not paths:
        raise ModelChoiceError('No models were found in the Verna model library.')
    raise ModelChoiceError(f"No model matches '{spec}'. Available: {listing(paths)}.")


def _conversation_arg(resume):
    """``-r <id>`` as the host's integer id; bare ``-r`` (True) is left to the app's picker."""
    if resume is None or resume is True:
        return None
    text = str(resume).strip()
    if not text.isdigit():
        raise ValueError(f"'{resume}' is not a conversation id. Run verna -r to pick a conversation.")
    return int(text)


class Session:
    """A host session plus the event stream that keeps it alive.

    The stream opens right after the session and stays open for the session's life (the
    host cancels a client's turn after 10 s without one); a background thread feeds its
    events into a queue that ``run_turn`` consumes. Events that arrive between turns are
    kept (the last ``IDLE_LIMIT``) for ``take_idle_events()``.

    ``turn_detached`` is True after a cancelled turn was given up on before the host
    finished it; until it does, the host answers a new message with a 409 HostError,
    which ``run_turn`` reports as status 'error' with the host's text.
    """

    def __init__(self, connection, folder, options):
        self.connection = connection
        self.client = connection.client
        self.folder = folder
        self.options = options
        self.lost = False
        self.sent = True          # False after a turn whose message never reached the host.
        self.deep_next = False
        self.turn_detached = False
        self.effort = None
        self.permission = None
        self.set_permission(options.permission or permissions.get_level())
        conversation_id = _conversation_arg(options.resume)
        self._events = queue.Queue()
        self._idle = deque(maxlen=IDLE_LIMIT)
        self._closing = False
        self._lock = threading.Lock()
        self._turn_state = None
        self._closed_prompts = set()  # ids the host closed (maybe before their prompt opened).
        self._open_prompt = None  # id of the approval/menu whose callback is running.
        self.on_lost = None       # Reader thread: called once the host is gone or closing.
        self.on_expired = None    # Reader thread: called with the id of an open prompt the host closed.
        self.client.open_session(folder, conversation_id=conversation_id,
                                 continue_latest=bool(options.continue_latest))
        self._reader = threading.Thread(target=self._read, name='verna-cli-events', daemon=True)
        self._reader.start()

    @property
    def conversation_id(self):
        return self.client.conversation_id

    # --- settings ----------------------------------------------------------

    def set_permission(self, level):
        """Permission level for this session only; the global setting is never written."""
        level = permissions.normalize(level)
        if level not in permissions.LEVELS:
            raise ValueError(f"Unknown permission level '{level}'. Choose one of: {', '.join(permissions.LEVELS)}.")
        self.permission = level
        return level

    def set_effort(self, value):
        options = [o.get('value') for o in self.client.thinking().get('options') or [] if isinstance(o, dict)]
        options = [str(o) for o in options if o is not None]
        for option in options:
            if option.casefold() == str(value).strip().casefold():
                self.effort = option
                return option
        if not options:
            raise ValueError('The current model has no effort levels.')
        raise ValueError(f"Unknown effort '{value}'. Choose one of: {', '.join(options)}.")

    def select_model(self, spec, on_loading=None):
        """Switch to the model ``spec`` names (unless it is already selected); ``on_loading(path)``
        is called before the switch, which can take minutes while the model loads."""
        data = self.client.models() or {}
        if data.get('backend') == 'strata' and data.get('error'):
            raise ModelChoiceError(str(data['error']))
        models = data.get('models') or []
        if data.get('backend') == 'strata' and not models:
            raise ModelChoiceError('No Strata presets found. Save one in the Strata app first.')
        path = resolve_model(spec, models)
        if not any(isinstance(m, dict) and m.get('path') == path and m.get('selected') for m in models):
            if on_loading and data.get('backend') != 'strata':  # A Strata preset is saved, not loaded, here.
                on_loading(path)
            self.client.set_model(path)
        return path

    # --- events ------------------------------------------------------------

    def _read(self):
        after, failed_at = 0, None
        while True:
            try:
                if not self._closing:  # A close() before the stream opened must still stop it.
                    for event in self.client.events(after=after):
                        failed_at = None
                        if self._closing:
                            break
                        if isinstance(event, dict) and isinstance(event.get('seq'), int):
                            after = event['seq']
                        self._events.put(event)
                        self._watch_event(event)
                        if self.lost:  # host_closing: the engine is going away for good.
                            return
            except Exception as exc:  # Any end of the stream other than close() means the host is unreachable...
                if self._closing:
                    break
                # ...unless it comes back at once: a read timeout or a stall of a few seconds
                # (swap, a busy host) used to end a healthy overnight turn. The host keeps the
                # events since `after`, so nothing is missed or delivered twice.
                failed_at = failed_at or time.monotonic()
                if not self.lost and time.monotonic() - failed_at < RESUME_WINDOW:
                    time.sleep(RESUME_PAUSE)
                    continue
                self._events.put(exc if isinstance(exc, HostLost)
                                 else HostLost(str(exc) or 'The connection to the Verna engine failed.'))
                self._mark_lost()
                return
            break
        self._events.put(_END)

    def _watch_event(self, event):
        """Reader thread: notice a closing host and approvals that expired while their prompt is open."""
        kind = event.get('kind') if isinstance(event, dict) else None
        data = event.get('data') if isinstance(event, dict) and isinstance(event.get('data'), dict) else {}
        if kind == 'host_closing':
            self._mark_lost()
        elif kind in ('confirm_closed', 'menu_closed') and data.get('id') is not None:
            self._closed_prompts.add(data['id'])
            if data['id'] == self._open_prompt:
                self._notify(self.on_expired, data['id'])

    def _mark_lost(self):
        self.lost = True
        self._notify(self.on_lost)

    def _notify(self, callback, *args):
        if callback is None or self._closing:
            return
        try:
            callback(*args)
        except Exception:  # A display hook must never stop the reader.
            pass

    def _take(self):
        try:
            return self._events.get(timeout=POLL)
        except queue.Empty:
            return None

    def _drain_stale(self):
        """Keep events that arrived between turns; remember if the stream already ended."""
        while True:
            try:
                item = self._events.get_nowait()
            except queue.Empty:
                return
            if item is _END or isinstance(item, BaseException):
                self.lost = True
            else:
                self._idle.append(item)

    def take_idle_events(self) -> list:
        """Return and forget the events (model broadcasts, late results...) received between turns."""
        self._drain_stale()
        events = list(self._idle)
        self._idle.clear()
        return events

    def close(self):
        """End the event stream (safely, from any thread) and wait briefly for the reader.

        ``close_events`` is repeated while the reader lives, so a close that lands just
        before the reader opened its stream still stops it.
        """
        self._closing = True
        end = time.monotonic() + 2
        while True:
            self.client.close_events()
            if self._reader is threading.current_thread() or not self._reader.is_alive():
                return
            self._reader.join(0.1)
            if not self._reader.is_alive() or time.monotonic() >= end:
                return

    # --- turns -------------------------------------------------------------

    @staticmethod
    def _guarded(call, *args, **kwargs):
        """Run a blocking client call on a worker thread so Ctrl+C cannot tear it apart.

        Returns ``(value, error, interrupted)``; ``interrupted`` is True when Ctrl+C was
        pressed while the call ran (the call is always allowed to finish).
        """
        box = {}

        def work():
            try:
                box['value'] = call(*args, **kwargs)
            except BaseException as exc:  # Handed back to the caller.
                box['error'] = exc

        worker = threading.Thread(target=work, name='verna-cli-call', daemon=True)
        interrupted = False
        try:
            worker.start()  # Waits for the thread to start; Ctrl+C can land here too.
        except KeyboardInterrupt:
            interrupted = True
        if worker.ident is None:  # Interrupted before the call began: nothing was sent.
            return None, None, True
        while True:
            try:
                worker.join(POLL)
                if not worker.is_alive():
                    break
            except KeyboardInterrupt:
                interrupted = True
        return box.get('value'), box.get('error'), interrupted

    def _cancel(self):
        """Ask the host to cancel this client's turn: 'ok', 'lost', or 'give_up' (Ctrl+C again meanwhile)."""
        _, error, interrupted = self._guarded(self.client.cancel)
        if isinstance(error, HostLost):
            return 'lost'
        if error is not None and not isinstance(error, HostError):
            raise error
        return 'give_up' if interrupted else 'ok'

    def cancel(self) -> bool:
        """Interrupt the running turn; safe to call from any thread (Esc in the app).

        Same path as a Ctrl+C inside ``run_turn``: the first call cancels the turn once on
        the host and starts the ``CANCEL_GRACE`` deadline; a second call stops waiting at
        once (status 'cancelled', ``turn_detached`` set). A call before the host accepted
        the message cancels it as soon as it is accepted (or keeps it from being sent).
        Returns False when no turn is running.
        """
        with self._lock:
            turn = self._turn_state
        if turn is None:
            return False
        self._request_cancel(turn)
        return True

    def _request_cancel(self, turn):
        with self._lock:
            turn.requests += 1
            if turn.requests > 1:
                turn.give_up = True
                return
        self._host_cancel(turn)

    def _host_cancel(self, turn):
        """Cancel ``turn`` on the host, once, after the host accepted it; starts the deadline."""
        with self._lock:
            if turn.host_cancelled or turn.request_id is None or not turn.requests:
                return
            turn.host_cancelled = True
            turn.deadline = time.monotonic() + CANCEL_GRACE
        try:
            outcome = self._cancel()
        except Exception:
            outcome = 'ok'  # Treated like a cancel the host ignored: the deadline still applies.
        if outcome == 'lost':
            turn.lost = True
        elif outcome == 'give_up':
            turn.give_up = True

    def _detach(self, parts):
        """Stop waiting for a cancelled turn the host has not finished yet."""
        self.turn_detached = True
        return TurnResult(''.join(parts), 'cancelled')

    def run_turn(self, text, *, attachments=(), autonomous=False, permission=None,
                 on_event, on_confirm, on_menu) -> TurnResult:
        """Send one message and follow it to its ``finished`` event.

        Ctrl+C never escapes: the first one cancels the turn and waits up to
        ``CANCEL_GRACE`` seconds for the host to finish it; a second one, or the deadline,
        stops waiting (status 'cancelled', ``turn_detached`` set). ``cancel()`` from another
        thread does the same. The callbacks all run on this thread, one at a time.

        ``on_event`` gets each event as the host sends it (``{'seq', 'kind', 'data'}``);
        ``on_confirm`` and ``on_menu`` get only that event's ``data`` (``id``, ``name``,
        ``args`` / ``question``, ``options``, ``allow_custom``...) and return the answer.

        ``permission`` (a level from ``tools.permissions.LEVELS``) applies to this turn only
        (the TUI's Plan mode sends 'read_only'); ``self.permission`` is left unchanged.
        """
        permission = permissions.normalize(permission)
        if permission is not None and permission not in permissions.LEVELS:
            raise ValueError(f"Unknown permission level '{permission}'.")
        parts = []
        turn = _Turn()
        with self._lock:
            if self._turn_state is not None:
                raise RuntimeError('A turn is already running in this session.')
            self._turn_state = turn
        try:
            return self._turn(turn, parts, text, attachments, autonomous,
                              permission or self.permission, on_event, on_confirm, on_menu)
        except KeyboardInterrupt:  # Last-resort net (Ctrl+C between two statements).
            if turn.request_id is not None:
                self.turn_detached = True
            return TurnResult(''.join(parts), 'cancelled')
        finally:
            with self._lock:
                self._turn_state = None

    def _turn(self, turn, parts, text, attachments, autonomous, permission, on_event, on_confirm, on_menu):
        self.sent = False
        if not self.lost:
            self._drain_stale()
        if self.lost:
            return TurnResult('', 'interrupted')
        if turn.requests:  # cancel() before the message left: never send it.
            return TurnResult('', 'cancelled')
        deep, self.deep_next = self.deep_next, False
        request_id, error, interrupted = self._guarded(
            self.client.send, text, attachments=attachments, autonomous=autonomous, deep=deep,
            thinking=self.effort, permission=permission)
        if isinstance(error, HostLost):
            self.lost = True
            return TurnResult('', 'interrupted')
        if isinstance(error, HostError):
            if interrupted or turn.requests:
                return TurnResult('', 'cancelled')
            return TurnResult(str(error), 'error')
        if error is not None:
            raise error
        if request_id is None:  # Ctrl+C before the message left.
            return TurnResult('', 'cancelled')
        with self._lock:
            turn.request_id = request_id
        self.sent = True
        self.turn_detached = False
        if interrupted:  # Ctrl+C while the host was accepting the message: cancel and drain as usual.
            self._request_cancel(turn)
        self._host_cancel(turn)  # A cancel() that arrived while the message was being sent.
        while True:
            try:
                if turn.lost:
                    self.lost = True
                    return TurnResult(''.join(parts), 'interrupted')
                if turn.give_up or (turn.deadline is not None and time.monotonic() >= turn.deadline):
                    return self._detach(parts)
                item = self._take()
                if item is None:
                    continue
                if item is _END or isinstance(item, BaseException):
                    self.lost = True
                    return TurnResult(''.join(parts), 'interrupted')
                kind = item.get('kind')
                data = item.get('data') if isinstance(item.get('data'), dict) else {}
                if kind == 'finished':
                    if data.get('request_id') != request_id:
                        continue
                    cancelled = bool(turn.requests)
                    result = data.get('result')
                    if cancelled or not isinstance(result, str) or not result.strip():
                        result = ''.join(parts)
                    outcome = TurnResult(result, 'cancelled' if cancelled else str(data.get('status') or 'completed'),
                                         '' if cancelled else str(data.get('reason') or ''),
                                         data.get('ledger') if isinstance(data.get('ledger'), dict) else None)
                    try:
                        on_event(item)
                    except KeyboardInterrupt:
                        pass  # The turn is already over.
                    return outcome
                if 'ui_request_id' in data and data['ui_request_id'] != request_id:
                    continue  # Another client's (or the desktop's) turn in the same conversation.
                if kind == 'text':
                    if data.get('kind') == 'delta':
                        parts.append(str(data.get('text') or ''))
                    elif data.get('kind') in ('reset', 'keep'):
                        parts.clear()  # Kept text stays on screen but is not the answer.
                on_event(item)
                if kind == 'confirm' and isinstance(data.get('id'), str):
                    answer = 'no' if turn.requests else self._ask(on_confirm, data, 'no')
                    self._answer(self.client.confirm, data['id'], 'no' if turn.requests else answer)
                elif kind == 'menu' and isinstance(data.get('id'), str):
                    answer = None if turn.requests else self._ask(on_menu, data, None)
                    self._answer(self.client.menu, data['id'], None if turn.requests else answer)
            except KeyboardInterrupt:
                self._request_cancel(turn)  # First: cancel on the host; second: stop waiting.
            except HostLost:
                self.lost = True
                return TurnResult(''.join(parts), 'interrupted')

    def _ask(self, callback, data, expired_default=None):
        """Run an approval/menu callback with the host's ``data``; while it is open,
        a ``*_closed`` event for its id calls ``on_expired`` (from the reader thread)."""
        self._open_prompt = data['id']
        if data['id'] in self._closed_prompts:  # Closed before we got here: it already expired.
            self._open_prompt = None
            self._notify(self.on_expired, data['id'])  # The app says "That request expired."
            return expired_default
        try:
            return callback(data)
        finally:
            self._open_prompt = None

    @staticmethod
    def _answer(post, pending_id, value):
        try:
            post(pending_id, value)
        except HostError:
            pass  # Expired (409) or already declined; the turn goes on.
