"""Rich-based rendering for the Verna interactive terminal."""
import time

DASH = '—'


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
    def tool_start(self, name, detail=''):
        self._end_thinking()
        self._break()
        self.console.print(f'⚙ {name} {detail}'.rstrip(), style='dim', markup=False, highlight=False)

    def tool_result(self, name, detail='', status='ok', duration=None):
        self._break()
        ok = str(status).lower() in ('ok', 'done', 'success', 'completed')
        mark = '✓' if ok else '✗'
        dur = f' ({duration:.1f}s)' if isinstance(duration, (int, float)) else ''
        self.last_tool = {'name': name, 'detail': detail, 'status': status}
        first = str(detail).splitlines()[0] if detail else ''
        if len(first) > 100:
            first = first[:99] + '…'
        self.console.print(f'{mark} {name} {first}{dur}'.replace(f'{name}  ', f'{name} ').rstrip(),
                           style='green' if ok else 'red', markup=False, highlight=False)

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
