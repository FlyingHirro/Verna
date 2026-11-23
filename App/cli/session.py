"""One terminal session on a Verna host: its host session, its event stream and its turns."""
import os
import queue
import threading
from pathlib import Path

from App.cli.client import HostError, HostLost
from App.cli.session_types import TurnResult
from tools import permissions

POLL = 0.2  # Seconds; short waits keep Ctrl+C responsive on Windows.
_END = object()  # The event stream ended quietly (close_events).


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
        names = {Path(path).stem.casefold(), Path(path).name.casefold(), str(model.get('name') or '').casefold()}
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
    """``-r <id>`` as the host's integer id; bare ``-r`` (True) is left to the REPL picker."""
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
    events into a queue that ``run_turn`` consumes.
    """

    def __init__(self, connection, folder, options):
        self.connection = connection
        self.client = connection.client
        self.folder = folder
        self.options = options
        self.lost = False
        self.deep_next = False
        self.effort = None
        self.permission = None
        self.set_permission(options.permission or permissions.get_level())
        conversation_id = _conversation_arg(options.resume)
        self._events = queue.Queue()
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

    def select_model(self, spec):
        models = self.client.models().get('models') or []
        path = resolve_model(spec, models)
        if not any(isinstance(m, dict) and m.get('path') == path and m.get('selected') for m in models):
            self.client.set_model(path)
        return path

    # --- events ------------------------------------------------------------

    def _read(self):
        try:
            for event in self.client.events():
                self._events.put(event)
        except HostLost as exc:
            self._events.put(exc)
        except Exception as exc:  # Any other end of the stream also means the host is unreachable.
            self._events.put(HostLost(str(exc) or 'The connection to the Verna engine failed.'))
        else:
            self._events.put(_END)

    def _take(self):
        while True:
            try:
                return self._events.get(timeout=POLL)
            except queue.Empty:
                continue

    def _drain_stale(self):
        """Drop events that arrived between turns; remember if the stream already ended."""
        while True:
            try:
                item = self._events.get_nowait()
            except queue.Empty:
                return
            if item is _END or isinstance(item, BaseException):
                self.lost = True

    def close(self):
        """End the event stream (safely, from any thread) and wait briefly for the reader."""
        self.client.close_events()
        if self._reader.is_alive() and self._reader is not threading.current_thread():
            self._reader.join(2)

    # --- turns -------------------------------------------------------------

    def run_turn(self, text, *, attachments=(), autonomous=False, on_event, on_confirm, on_menu) -> TurnResult:
        if not self.lost:
            self._drain_stale()
        if self.lost:
            return TurnResult('', 'interrupted')
        deep, self.deep_next = self.deep_next, False
        try:
            request_id = self.client.send(text, attachments=attachments, autonomous=autonomous, deep=deep,
                                          thinking=self.effort, permission=self.permission)
        except HostLost:
            self.lost = True
            return TurnResult('', 'interrupted')
        except HostError as exc:
            return TurnResult(str(exc), 'error')
        parts = []
        cancelled = False
        while True:
            try:
                item = self._take()
                if item is _END or isinstance(item, BaseException):
                    self.lost = True
                    return TurnResult(''.join(parts), 'interrupted')
                kind = item.get('kind')
                data = item.get('data') if isinstance(item.get('data'), dict) else {}
                if kind == 'finished':
                    if data.get('request_id') != request_id:
                        continue
                    result = data.get('result')
                    if cancelled or not isinstance(result, str) or not result.strip():
                        result = ''.join(parts)
                    turn = TurnResult(result, 'cancelled' if cancelled else str(data.get('status') or 'completed'))
                    try:
                        on_event(item)
                    except KeyboardInterrupt:
                        pass  # The turn is already over.
                    return turn
                if 'ui_request_id' in data and data['ui_request_id'] != request_id:
                    continue  # Another client's (or the desktop's) turn in the same conversation.
                if kind == 'text':
                    if data.get('kind') == 'delta':
                        parts.append(str(data.get('text') or ''))
                    elif data.get('kind') == 'reset':
                        parts.clear()
                on_event(item)
                if kind == 'confirm' and isinstance(data.get('id'), str):
                    self._answer(self.client.confirm, data['id'], 'no' if cancelled else on_confirm(item))
                elif kind == 'menu' and isinstance(data.get('id'), str):
                    self._answer(self.client.menu, data['id'], None if cancelled else on_menu(item))
            except KeyboardInterrupt:
                if cancelled:
                    continue  # Already cancelling; keep draining until the host finishes the turn.
                cancelled = True
                try:
                    self.client.cancel()
                except HostLost:
                    self.lost = True
                    return TurnResult(''.join(parts), 'interrupted')
                except HostError:
                    pass
            except HostLost:
                self.lost = True
                return TurnResult(''.join(parts), 'interrupted')

    @staticmethod
    def _answer(post, pending_id, value):
        try:
            post(pending_id, value)
        except HostError:
            pass  # Expired (409) or already declined; the turn goes on.
