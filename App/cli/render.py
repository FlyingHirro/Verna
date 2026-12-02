"""Tool-event helpers shared by the full-screen app: argument parsing, one-line summaries, error text."""
import json

SUMMARY_LIMIT = 100
OK_STATUSES = frozenset({'ok', 'returned', 'done', 'success', 'completed'})
_TARGET_KEYS = ('path', 'file', 'filename', 'url', 'command', 'cmd', 'query', 'pattern', 'destination',
                'target', 'name', 'titulo', 'title')


def tool_ok(status) -> bool:
    """A tool result status as the engine publishes it ('returned' is a normal return)."""
    return str(status).lower() in OK_STATUSES


def _one_line(text, limit=SUMMARY_LIMIT) -> str:
    text = ' '.join(str(text or '').split())
    return text if len(text) <= limit else text[:limit - 1] + '…'


def parse_args(detail):
    """The tool arguments carried in a tool event's ``detail`` (JSON text), else None."""
    if isinstance(detail, dict):
        return detail
    try:
        value = json.loads(detail) if isinstance(detail, str) else None
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def tool_summary(name, detail) -> str:
    """'<action> <path|command|url...>' from a tool start's arguments, one line, ~100 chars."""
    args = parse_args(detail)
    if args is None:
        return _one_line(detail)
    parts = []
    action = args.get('action') or args.get('operation') or args.get('acao')
    if isinstance(action, str):
        parts.append(action)
    paths = args.get('paths')
    if isinstance(paths, list) and paths and all(isinstance(p, str) for p in paths):
        shown = ', '.join(paths[:2]) + (f' +{len(paths) - 2}' if len(paths) > 2 else '')
        return _one_line(' '.join([*parts, shown]))
    argv = args.get('argv')
    if not args.get('command') and isinstance(argv, list) and argv:
        words = [f'"{w}"' if isinstance(w, str) and (' ' in w or not w) else str(w) for w in argv]
        return _one_line(' '.join([*parts, '$ ' + ' '.join(words)]))
    for key in _TARGET_KEYS:
        value = args.get(key)
        if isinstance(value, (str, int, float)) and not isinstance(value, bool) and str(value).strip():
            parts.append(('$ ' if key in ('command', 'cmd') else '') + str(value))
            break
    return _one_line(' '.join(parts))


def _result_error(detail) -> str:
    """The error message of a tool result (normalized result JSON or plain text)."""
    value = parse_args(detail)
    if value is not None:
        error = value.get('error')
        if isinstance(error, dict):
            error = error.get('message')
        if error:
            return str(error)
    return str(detail or '').strip().splitlines()[0] if str(detail or '').strip() else ''
