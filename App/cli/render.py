"""Rich-based rendering for the Verna interactive terminal."""
import json
import time

DASH = '—'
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


class Renderer:
    def __init__(self, console, show_thinking=False):
        self.console = console
        self.show_thinking = show_thinking
        self._thinking_since = None
        self._thought_buf = []
        self._midline = False
        self.last_tool = None

    # internals
    def _write(self, s, **kw):
        self.console.print(s, end='', markup=False, highlight=False, soft_wrap=True, **kw)

    def _break(self):
        if self._midline:
            self.console.print()
            self._midline = False

    def toggle_thinking(self):
        self.show_thinking = not self.show_thinking
        return self.show_thinking

    # streaming
    def start_thinking(self):
        """Start the 'thought for Ns' clock (and say 'thinking…' when thinking is hidden)."""
        if self._thinking_since is None:
            self._thinking_since = time.monotonic()
            if not self.show_thinking:
                self.console.print('thinking…', style='dim', markup=False, highlight=False)

    def thought(self, s):
        if not s:
            return
        self.start_thinking()
        self._thought_buf.append(s)
        if self.show_thinking:
            self._write(s, style='dim italic')
            self._midline = not s.endswith('\n')

    def _end_thinking(self):
        if self._thinking_since is None:
            return
        secs = max(0, round(time.monotonic() - self._thinking_since))
        self._thinking_since = None
        self._break()
        self.console.print(f'thought for {secs}s', style='dim', markup=False, highlight=False)

    def text_delta(self, s):
        self._end_thinking()
        if s:
            self._write(s)
            self._midline = not s.endswith('\n')

    def text_reset(self):
        self._break()
        self.console.print('(response restarted)', style='dim', markup=False)

    # tools
    def tool_start(self, name, summary=''):
        self._end_thinking()
        self._break()
        self.console.print(f'⚙ {name} {_one_line(summary)}'.rstrip(), style='dim', markup=False, highlight=False)

    def tool_result(self, name, summary='', status='ok', duration=None, detail=None):
        """One line: ✓/✗, tool, its short summary, duration; a failure adds the first line
        of ``detail`` (the result). Ctrl+O prints the whole ``detail``."""
        self._break()
        ok = tool_ok(status)
        mark = '✓' if ok else '✗'
        dur = f' ({duration:.1f}s)' if isinstance(duration, (int, float)) else ''
        detail = summary if detail is None else detail
        self.last_tool = {'name': name, 'detail': detail, 'status': status}
        line = _one_line(summary)
        if not ok:
            reason = _one_line(_result_error(detail)) if detail != summary else ''
            line = ' — '.join(part for part in (line, reason or str(status)) if part)
        self.console.print(_one_line(f'{mark} {name} {line}'.rstrip(), SUMMARY_LIMIT + 40) + dur,
                           style='green' if ok else 'red', markup=False, highlight=False)

    def checklist(self, plan):
        """An update_plan call as a checklist: [x] completed, [>] in progress, [ ] pending."""
        self._end_thinking()
        self._break()
        marks = {'completed': '[x]', 'in_progress': '[>]'}
        for item in plan or []:
            if isinstance(item, dict):
                step, status = item.get('step') or '', item.get('status')
            else:
                step, status = item, None
            self.console.print(f"{marks.get(status, '[ ]')} {_one_line(step, 200)}",
                               style='bold' if status == 'in_progress' else ('dim' if status == 'completed' else None),
                               markup=False, highlight=False)

    def expand_last_tool(self):
        if self.last_tool and self.last_tool.get('detail'):
            self.console.print(str(self.last_tool['detail']), style='dim', markup=False, highlight=False)

    def plan(self, steps):
        self._break()
        for i, step in enumerate(steps or [], 1):
            if isinstance(step, dict):
                step = step.get('step') or step.get('text') or step.get('title') or str(step)
            self.console.print(f'{i}. {step}', markup=False, highlight=False)

    def finish(self, result=None):
        self._end_thinking()
        self._break()
        if result:
            self.console.print(str(result), style='dim', markup=False, highlight=False)

    def notice(self, s):
        self._break()
        self.console.print(str(s), style='yellow', markup=False, highlight=False)

    def status_line(self, state):
        state = state or {}

        def get(k):
            v = state.get(k)
            return DASH if v in (None, '') else v

        used, mx = state.get('ctx_used'), state.get('ctx_max')
        ctx = f'ctx {used if used is not None else DASH}/{mx if mx is not None else DASH}'
        rate = state.get('rate')
        rate_s = f'{rate:g} tok/s' if isinstance(rate, (int, float)) else f'{DASH} tok/s'
        queue = state.get('queue')
        queue_s = f'queue {queue if queue is not None else DASH}'
        return ' · '.join([str(get('model')), str(get('effort')), str(get('permission')), ctx, rate_s, queue_s])
