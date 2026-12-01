"""Background commands as services: their news is pushed into later tool results.

While a command started in this turn keeps running in the background (a dev server, a
watcher), the model should not have to poll it. ``attach`` adds a compact ``services``
field to a tool result's data, only when something new happened since the last report:

- new lines that look like errors or warnings (``NOTABLE``), capped per session;
- the session's exit (``running: false`` and ``exit_code``), once.

Other new lines are only counted ("N other new lines omitted"); ``process_session`` poll
shows them. With nothing new, the result is returned unchanged (byte-identical), so the
prompt stays cache-friendly.

Cursors are per session and only move forward. They start at what the model was already
shown (the ``_Output`` read cursor of ``tools.process_session``) and skip whatever a later
poll showed, so a line is reported at most once.
"""
import re
import threading

from tools import execution_control as execution
from tools import tool_result

NOTABLE = re.compile(r'error|exception|traceback|failed|warn|panic|err!', re.IGNORECASE)
_ANSI = re.compile(r'\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07')
MAX_LINES = 8
MAX_CHARS = 800
MAX_LINE_CHARS = 300
COMMAND_CHARS = 80

_lock = threading.Lock()
_cursors = {}  # session id -> _Cursor


def notable(line):
    return bool(NOTABLE.search(line))


def command_label(origin):
    """A short label for the command a session runs (from its original arguments)."""
    args = origin.get('args') or {}
    if isinstance(args.get('command'), str) and args['command'].strip():
        text = args['command']
    elif isinstance(args.get('argv'), list) and args['argv']:
        text = ' '.join(str(part) for part in args['argv'])
    else:
        text = f"{args.get('language') or origin.get('tool') or 'command'} code"
    text = ' '.join(text.split())
    return text if len(text) <= COMMAND_CHARS else text[:COMMAND_CHARS - 1] + '…'


class _Cursor:
    def __init__(self, session):
        self.stdout = session.stdout.cursor
        self.stderr = session.stderr.cursor
        self.omitted = 0
        self.ended = False

    def advance(self, session):
        """The news of one session since the last call, or None."""
        with session.lock:
            finished = session.finished.is_set()
            texts = []
            for name in ('stdout', 'stderr'):
                output = getattr(session, name)
                # Lines a poll already showed (its read cursor) are not news either.
                start = max(getattr(self, name), output.cursor, output.start)
                text = output.text_from(start)
                if not finished:  # Keep a partial last line for the next report.
                    text = text[:max(text.rfind('\n'), text.rfind('\r')) + 1]
                setattr(self, name, start + len(text))
                texts.append(text)
            exit_code = session.exit_code
            seen_exit = session.terminal_reported
        lines = [line for line in (_ANSI.sub('', raw).strip() for text in texts for raw in text.splitlines())
                 if line]
        found = [line for line in lines if notable(line)]
        self.omitted += len(lines) - len(found)
        ended = finished and not self.ended
        self.ended = finished
        if ended and seen_exit:
            return None  # A poll already showed the exit and its output.
        if not found and not ended:
            return None
        kept, size = [], 0
        for line in found:
            line = line[:MAX_LINE_CHARS]
            if len(kept) >= MAX_LINES or size + len(line) > MAX_CHARS:
                break
            kept.append(line)
            size += len(line)
        self.omitted += len(found) - len(kept)
        item = {'session_id': session.id, 'command': command_label(session.origin), 'running': not finished}
        if finished:
            item['exit_code'] = exit_code
        if kept:
            item['lines'] = kept
        if self.omitted:
            item['omitted'] = f'{self.omitted} other new lines omitted (process_session poll shows output)'
            self.omitted = 0
        return item


def delta(control=None):
    """News of this turn's command sessions since the last call: a list, empty when nothing is new."""
    from tools import process_session
    owner = execution.current() if control is None else control
    if owner is None:
        return []
    with process_session._lock:
        live = dict(process_session._sessions)
    news = []
    with _lock:
        for identity in [identity for identity in _cursors if identity not in live]:
            del _cursors[identity]
        for session in live.values():
            if session.control is not owner:
                continue
            cursor = _cursors.get(session.id)
            if cursor is None:
                with session.lock:
                    cursor = _cursors[session.id] = _Cursor(session)
            if cursor.ended:
                continue
            item = cursor.advance(session)
            if item:
                news.append(item)
    return news


def attach(result, control=None):
    """``result`` with this turn's service news in its data; the same object when nothing is new."""
    news = delta(control)
    if not news:
        return result
    envelope = tool_result.normalize(result)
    data = envelope['data']
    data = {**data, 'services': news} if isinstance(data, dict) else {'output': data, 'services': news}
    return tool_result.dumps({**envelope, 'data': data})
