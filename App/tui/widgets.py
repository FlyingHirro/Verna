"""Widgets of the full-screen app: the prompt input and the chat transcript blocks.

Transcript blocks draw themselves in ``render()`` with the current theme's colours, so a
theme switch recolours what is already on screen. Each has ``plain`` (its text) for tests.
"""
import time

from rich.console import Group
from rich.table import Table
from rich.text import Text
from textual import events
from textual.containers import VerticalScroll
from textual.message import Message
from textual.widget import Widget
from textual.widgets import Markdown, TextArea

from App.cli.render import _one_line, _result_error, parse_args, tool_ok

# Fallbacks for the theme variables the screens read (see VernaApp.get_theme_variable_defaults).
PALETTE = {
    'verna-ver': '#626a7e',
    'verna-na': '#f2f4f8',
    'verna-muted': '#8a91a5',
    'verna-text': '#e4e7ee',
    'mode-chat': '#f2f4f8',
    'mode-auto': '#9ece6a',
    'mode-plan': '#7aa2f7',
}
_THEME_FALLBACKS = {
    'primary': '#f2f4f8',
    'secondary': '#7aa2f7',
    'success': '#9ece6a',
    'warning': '#e0af68',
    'error': '#f7768e',
    'foreground': '#e4e7ee',
}
SPINNER = '⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏'
SPIN_SECONDS = 0.08
FLUSH_SECONDS = 0.05      # Streamed answer text reaches the Markdown widget at most 20 times a second.
BLOCK_LINES = 12          # Lines of command output / diff shown before Ctrl+O expands the block.
BLOCK_MAX_LINES = 400     # Lines kept when expanded.
QUEUED_TEXT = 'Queued behind another request…'
NEWLINE_KEYS = frozenset({'shift+enter', 'ctrl+j', 'alt+enter'})


def palette(app) -> dict:
    """PALETTE plus the theme's semantic colours, as hex strings for Rich styles."""
    variables = getattr(app, 'theme_variables', None) or {}
    colours = {name: variables.get(name) or value for name, value in PALETTE.items()}
    colours.update({name: variables.get(name) or value for name, value in _THEME_FALLBACKS.items()})
    return colours


def tool_title(name) -> str:
    """'read_file' -> 'Read file' (the last word of a namespaced tool name)."""
    words = str(name or 'tool').rsplit(' ', 1)[-1].replace('_', ' ').strip() or 'tool'
    return words[0].upper() + words[1:]


def tool_key(data: dict):
    """What pairs a tool result with its start: the call id when the event has one, else the
    name (calls of the same tool then pair oldest first)."""
    for field in ('call_id', 'tool_call_id', 'id'):
        if data.get(field) is not None:
            return (field, str(data[field]))
    return str(data.get('name') or 'tool')


def is_plan_tool(name) -> bool:
    return str(name or '').rsplit(' ', 1)[-1] == 'update_plan'


def _result_fields(detail) -> dict:
    """The fields of a tool result: the normalized envelope's ``data`` merged over its top level."""
    value = parse_args(detail)
    if value is None:
        return {}
    data = value.get('data')
    return {**value, **data} if isinstance(data, dict) else value


def tool_block(args, detail):
    """(kind, title, body) for a result worth a bordered block: a diff or a command's output."""
    fields = _result_fields(detail)
    diff = fields.get('diff')
    if isinstance(diff, str) and diff.strip():
        return 'diff', str(fields.get('path') or (args or {}).get('path') or 'diff'), diff
    command = (args or {}).get('command') or (args or {}).get('cmd')
    if isinstance(command, (list, tuple)):
        command = ' '.join(str(part) for part in command)
    if isinstance(command, str) and command.strip():
        output = ''
        for key in ('output', 'stdout', 'text', 'result'):
            if isinstance(fields.get(key), str) and fields[key].strip():
                output = fields[key]
                break
        if isinstance(fields.get('stderr'), str) and fields['stderr'].strip():
            output = (output + '\n' if output else '') + fields['stderr']
        if not output and not fields:
            output = str(detail or '')
        return 'output', '$ ' + _one_line(command, 200), output.rstrip()
    return None


class PromptInput(TextArea):
    """The message box: Enter sends (``Submitted``); the text stays until the app clears it."""

    class Submitted(Message):
        def __init__(self, input: 'PromptInput', text: str):
            super().__init__()
            self.input = input
            self.text = text

        @property
        def control(self) -> 'PromptInput':
            return self.input

    class MentionRequested(Message):
        """``@`` was typed at the start of a word: the app opens the file finder."""

        def __init__(self, input: 'PromptInput'):
            super().__init__()
            self.input = input

        @property
        def control(self) -> 'PromptInput':
            return self.input

    def _at_word_start(self) -> bool:
        row, column = self.cursor_location
        if column == 0:
            return True
        line = self.document.get_line(row)
        return column <= len(line) and line[column - 1].isspace()

    async def _on_key(self, event: events.Key) -> None:
        if event.character == '@' and not self.read_only and self._at_word_start():
            await super()._on_key(event)  # The @ stays; the finder adds the path after it.
            self.post_message(self.MentionRequested(self))
            return
        if event.key == 'enter':
            event.stop()
            event.prevent_default()
            if self.text.strip():
                self.post_message(self.Submitted(self, self.text))
            return
        if event.key in NEWLINE_KEYS:  # Shift+Enter arrives as ctrl+j on Windows (App.tui.keys).
            event.stop()
            event.prevent_default()
            self.insert_newline()
            return
        await super()._on_key(event)

    def insert_newline(self) -> None:
        if self.read_only:
            return
        result = self.replace('\n', *self.selection)
        self.move_cursor(result.end_location)


class Block(Widget):
    """A transcript block drawn from its state by ``content()`` (a Rich renderable)."""

    DEFAULT_CSS = 'Block { height: auto; }'

    def content(self, colours: dict):
        raise NotImplementedError

    def render(self):
        return self.content(palette(self.app))

    @property
    def plain(self) -> str:
        content = self.content(palette(self.app))
        if isinstance(content, Group):
            return '\n'.join(part.plain for part in content.renderables if isinstance(part, Text))
        return content.plain


class UserMessage(Block):
    def __init__(self, text: str, **kwargs):
        super().__init__(**kwargs)
        self.text = text

    def content(self, colours):
        return Text(self.text, style=colours['foreground'])


class StatusNote(Block):
    """An inline status line: queued, interrupted, failed…"""

    def __init__(self, text: str, tone: str = 'muted', **kwargs):
        super().__init__(**kwargs)
        self.text = text
        self.tone = tone

    def content(self, colours):
        colour = {'warning': colours['warning'], 'error': colours['error']}.get(self.tone, colours['verna-muted'])
        return Text(self.text, style=colour if self.tone != 'muted' else f'italic {colour}')


class CommandOutput(Block):
    """What a slash command printed (``/status``, ``/model``…), as a quiet block."""

    def __init__(self, text: str, **kwargs):
        super().__init__(**kwargs)
        self.text = str(text or '').rstrip()

    def content(self, colours):
        return Text(self.text, style=colours['foreground'])


class AnswerBlock(Markdown):
    """Verna's answer as Markdown. ``feed`` buffers streamed text; ``flush`` hands what was
    buffered to the widget in one ``append`` (``updates`` counts those widget updates)."""

    def __init__(self, **kwargs):
        super().__init__('', **kwargs)
        self.text = ''
        self.updates = 0
        self._pending = ''
        self._last = None
        self._ready = False  # Markdown's own mount-time update('') has run.

    def feed(self, text: str) -> None:
        self.text += text
        self._pending += text

    def flush(self) -> None:
        if not self._pending or not self._ready:
            return
        chunk, self._pending = self._pending, ''
        self.updates += 1
        self._last = self.append(chunk)

    def reset(self) -> None:
        self.text = self._pending = ''
        if self._ready:
            self.updates += 1
            self._last = self.update('')

    def on_mount(self) -> None:
        # Markdown._on_mount (dispatched after this handler) resets the text with update('');
        # append only once the Mount message has been handled.
        self.call_next(self._become_ready)

    def _become_ready(self) -> None:
        self._ready = True
        self.flush()

    async def settle(self) -> None:
        """Wait until every update handed to the widget has been applied."""
        while self._last is not None and not self._last.is_done:
            await self._last


class ThinkingLine(Block):
    """``⠋ Thinking…`` while the model reasons, then ``Thought for Ns``; click / Ctrl+T shows
    the reasoning text."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.text = ''
        self.started = time.monotonic()
        self.seconds = None
        self.expanded = False
        self._frame = 0
        self._timer = None

    @property
    def done(self) -> bool:
        return self.seconds is not None

    def on_mount(self) -> None:
        if not self.done:
            self._timer = self.set_interval(SPIN_SECONDS, self._spin)

    def _spin(self) -> None:
        self._frame += 1
        self.refresh()

    def add(self, text: str) -> None:
        self.text += text
        if self.expanded:
            self.refresh(layout=True)

    def finish(self) -> None:
        if self.done:
            return
        self.seconds = max(0, round(time.monotonic() - self.started))
        if self._timer is not None:
            self._timer.stop()
        self.refresh(layout=True)

    def toggle(self) -> None:
        self.expanded = not self.expanded
        self.refresh(layout=True)

    def on_click(self) -> None:
        self.toggle()

    def content(self, colours):
        muted = colours['verna-muted']
        line = Text(no_wrap=True, overflow='ellipsis')
        if self.done:
            line.append(f'Thought for {self.seconds}s', style=f'italic {muted}')
            if self.text.strip():
                line.append(' ▾' if self.expanded else ' ▸', style=muted)
        else:
            line.append(SPINNER[self._frame % len(SPINNER)] + ' ', style=colours['primary'])
            line.append('Thinking…', style=f'italic {muted}')
        if self.expanded and self.text.strip():
            return Group(line, Text(self.text.strip(), style=f'italic {muted}'))
        return line


class ToolLine(Block):
    """``→ Read file src/app.py`` while running; ``✓ … 0.4s`` or ``✗ … — reason`` after."""

    def __init__(self, name: str, summary: str = '', args=None, **kwargs):
        super().__init__(**kwargs)
        self.tool = name
        self.summary = _one_line(summary)
        self.args = args
        self.state = 'running'
        self.reason = ''
        self.duration = None
        self.detail = None
        self.block = None

    def finish(self, status, duration=None, detail=None) -> None:
        ok = tool_ok(status)
        self.state = 'ok' if ok else 'error'
        self.duration = duration
        self.detail = self.summary if detail is None else detail
        if not ok:
            reason = _one_line(_result_error(detail)) if detail not in (None, self.summary) else ''
            self.reason = reason or str(status)
        self.refresh(layout=True)

    def content(self, colours):
        mark, colour = {'running': ('→', colours['secondary']), 'ok': ('✓', colours['success']),
                        'error': ('✗', colours['error'])}[self.state]
        line = Text(no_wrap=True, overflow='ellipsis')
        line.append(mark + ' ', style=f'bold {colour}')
        line.append(tool_title(self.tool), style=f"bold {colours['foreground']}")
        if self.summary:
            line.append(' ' + self.summary, style=colours['verna-muted'])
        if self.state == 'error':
            line.append(' — ' + self.reason, style=colours['error'])
        if isinstance(self.duration, (int, float)):
            line.append(f' {self.duration:.1f}s', style=colours['verna-muted'])
        return line


class ToolBlock(Block):
    """A bordered block: a command and its output, or a diff. Long bodies collapse; click or
    Ctrl+O expands them."""

    def __init__(self, kind: str, title: str, body: str, ok: bool = True, **kwargs):
        super().__init__(classes='-ok' if ok else '-error', **kwargs)
        self.kind = kind
        self.title = title
        self.lines = str(body or '').replace('\r\n', '\n').split('\n')[:BLOCK_MAX_LINES]
        while self.lines and not self.lines[-1].strip():
            self.lines.pop()
        self.expanded = False

    def toggle(self) -> None:
        self.expanded = not self.expanded
        self.refresh(layout=True)

    def on_click(self) -> None:
        self.toggle()

    def _line_style(self, line, colours):
        if self.kind != 'diff':
            return colours['foreground']
        if line.startswith(('+++', '---')):
            return f"bold {colours['foreground']}"
        if line.startswith('@@'):
            return colours['secondary']
        if line.startswith('+'):
            return colours['success']
        if line.startswith('-'):
            return colours['error']
        return colours['verna-muted']

    def content(self, colours):
        parts = [Text(self.title, style=f"bold {colours['foreground']}", no_wrap=True, overflow='ellipsis')]
        shown = self.lines if self.expanded else self.lines[:BLOCK_LINES]
        for line in shown:
            parts.append(Text(line, style=self._line_style(line, colours), no_wrap=True, overflow='ellipsis'))
        hidden = len(self.lines) - len(shown)
        if hidden > 0:
            parts.append(Text(f'… {hidden} more lines (ctrl+o)', style=f"italic {colours['verna-muted']}"))
        return Group(*parts)


class PlanChecklist(Block):
    """``update_plan`` steps: [x] completed, [>] in progress, [ ] pending."""

    MARKS = {'completed': '[x]', 'in_progress': '[>]'}

    def __init__(self, steps, **kwargs):
        super().__init__(**kwargs)
        self.steps = []
        self.set_steps(steps)

    def set_steps(self, steps) -> None:
        self.steps = []
        for item in steps or []:
            if isinstance(item, dict):
                step = item.get('step') or item.get('text') or item.get('title') or ''
                status = item.get('status')
            else:
                step, status = item, None
            self.steps.append((_one_line(step, 200), status))
        self.refresh(layout=True)

    def content(self, colours):
        text = Text()
        for index, (step, status) in enumerate(self.steps):
            if index:
                text.append('\n')
            mark = self.MARKS.get(status, '[ ]')
            if status == 'completed':
                text.append(f'{mark} {step}', style=colours['verna-muted'])
            elif status == 'in_progress':
                text.append(f'{mark} {step}', style=f"bold {colours['primary']}")
            else:
                text.append(f'{mark} {step}', style=colours['foreground'])
        return text


class Transcript(VerticalScroll):
    """The conversation: user blocks, answers, thinking, tools, plans and status notes."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._answer = None
        self._thinking = None
        self._running_tools = {}       # tool key -> its running ToolLines, oldest first
        self._flush_due = False
        self.last_tool = None

    def on_mount(self) -> None:
        self.anchor()  # Follow new content until the user scrolls up.

    def _add(self, widget):
        self.mount(widget)
        return widget

    def _close_answer(self) -> None:
        if self._answer is not None:
            self._answer.flush()
            self._answer = None

    # --- user / answer -------------------------------------------------------

    def add_user(self, text: str) -> UserMessage:
        self.end_turn()
        self.anchor()
        return self._add(UserMessage(text))

    def answer_delta(self, text: str) -> None:
        if not text:
            return
        self.thinking_done()
        if self._answer is None:
            self._answer = self._add(AnswerBlock())
        self._answer.feed(text)
        if not self._flush_due:
            self._flush_due = True
            self.set_timer(FLUSH_SECONDS, self._flush)

    def _flush(self) -> None:
        self._flush_due = False
        if self._answer is not None:
            self._answer.flush()

    def answer_reset(self) -> None:
        if self._answer is not None:
            self._answer.reset()

    # --- thinking ------------------------------------------------------------

    def thinking(self, text: str) -> None:
        if not text:
            return
        if self._thinking is None:
            self._close_answer()
            self._thinking = self._add(ThinkingLine())
        self._thinking.add(text)

    def thinking_done(self) -> None:
        if self._thinking is not None:
            self._thinking.finish()
            self._thinking = None

    def toggle_thinking(self) -> bool:
        lines = list(self.query(ThinkingLine))
        if not lines:
            return False
        lines[-1].toggle()
        return True

    # --- tools / plan / status ---------------------------------------------------

    def tool_start(self, name: str, summary: str = '', args=None, *, key=None) -> ToolLine:
        self.thinking_done()
        self._close_answer()
        line = self._add(ToolLine(name, summary, args))
        self._running_tools.setdefault(name if key is None else key, []).append(line)
        self.last_tool = line
        return line

    def tool_result(self, name: str, summary: str, status, duration=None, detail=None, *,
                    key=None) -> ToolLine:
        self.thinking_done()
        self._close_answer()
        key = name if key is None else key
        running = self._running_tools.get(key) or []
        line = running.pop(0) if running else None
        if not running:
            self._running_tools.pop(key, None)
        if line is None:
            line = self._add(ToolLine(name, summary))
        line.finish(status, duration, detail)
        block = tool_block(line.args, detail)
        if block is not None:
            kind, title, body = block
            if body.strip() or kind == 'output':
                line.block = ToolBlock(kind, title, body or '(no output)', ok=tool_ok(status))
                self.mount(line.block, after=line)
        self.last_tool = line
        return line

    def expand_last_tool(self) -> bool:
        line = self.last_tool
        if line is None:
            return False
        if line.block is None:
            if not line.detail or line.detail == line.summary:
                return False
            line.block = ToolBlock('output', tool_title(line.tool), str(line.detail), ok=line.state != 'error')
            self.mount(line.block, after=line)
        line.block.toggle()
        return True

    def plan(self, steps) -> PlanChecklist:
        self.thinking_done()
        self._close_answer()
        children = list(self.children)
        if children and isinstance(children[-1], PlanChecklist):
            children[-1].set_steps(steps)
            return children[-1]
        return self._add(PlanChecklist(steps))

    def status(self, text: str, tone: str = 'muted') -> StatusNote:
        self._close_answer()
        return self._add(StatusNote(text, tone))

    def command_output(self, text: str) -> CommandOutput:
        self._close_answer()
        self.anchor()
        return self._add(CommandOutput(text))

    def shell_output(self, command: str, output: str, code: int) -> ToolBlock:
        """A ``!command`` and its output as a bordered block (Ctrl+O / click expands it)."""
        self._close_answer()
        self.anchor()
        block = self._add(ToolBlock('output', f'$ {command}', output or '(no output)', ok=code == 0))
        self.last_tool = None
        return block

    def add_answer(self, text: str) -> None:
        """A saved answer (an opened conversation): the whole Markdown at once."""
        if not str(text or '').strip():
            return
        self.end_turn()
        self.answer_delta(str(text))
        self._close_answer()

    def end_turn(self) -> None:
        """Flush streamed text and settle live blocks (spinners, running tools)."""
        self.thinking_done()
        self._close_answer()
        self._running_tools.clear()


class StatusBar(Widget):
    """Footer: spinner + ``esc interrupt`` while busy, ``ctx used/max (pct%) · rate tok/s``,
    ``ctrl+p commands``."""

    DEFAULT_CSS = 'StatusBar { height: 1; }'

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.busy = False
        self.interrupting = False
        self.task_status = None
        self.used = None
        self.maximum = None
        self.rate = None
        self._frame = 0
        self._timer = None

    def on_mount(self) -> None:
        self._timer = self.set_interval(SPIN_SECONDS, self._spin, pause=not self.busy)

    def _spin(self) -> None:
        self._frame += 1
        self.refresh()

    def set_busy(self, busy: bool) -> None:
        self.busy = busy
        self.interrupting = False
        self.task_status = None
        if self._timer is not None:
            self._timer.resume() if busy else self._timer.pause()
        self.refresh()

    def set_interrupting(self) -> None:
        self.interrupting = True
        self.refresh()

    def set_task_status(self, status) -> None:
        self.task_status = status
        self.refresh()

    def set_context(self, used=None, maximum=None, rate=None) -> None:
        if used is not None:
            self.used = used
        if maximum is not None:
            self.maximum = maximum
        if rate is not None:
            self.rate = rate
        self.refresh()

    def _parts(self, colours):
        muted, text = colours['verna-muted'], colours['foreground']
        left = Text(no_wrap=True)
        if self.busy:
            left.append(SPINNER[self._frame % len(SPINNER)] + ' ', style=colours['primary'])
            if self.interrupting:
                left.append('interrupting… ', style=f'italic {muted}')
                left.append('esc', style=text)
                left.append(' give up', style=muted)
            else:
                doing = {'queued': 'queued', 'waiting': 'waiting for approval'}.get(self.task_status)
                if doing:
                    left.append(doing + '  ', style=f'italic {muted}')
                left.append('esc', style=text)
                left.append(' interrupt', style=muted)
        middle = Text(no_wrap=True, overflow='ellipsis')
        if self.used is not None or self.maximum is not None:
            used = self.used if self.used is not None else '—'
            maximum = self.maximum if self.maximum is not None else '—'
            middle.append(f'ctx {used}/{maximum}', style=muted)
            if isinstance(self.used, (int, float)) and isinstance(self.maximum, (int, float)) and self.maximum > 0:
                middle.append(f' ({round(100 * self.used / self.maximum)}%)', style=muted)
            if isinstance(self.rate, (int, float)):
                middle.append(f' · {self.rate:g} tok/s', style=muted)
        right = Text(no_wrap=True)
        right.append('ctrl+p', style=text)
        right.append(' commands', style=muted)
        return left, middle, right

    def render(self):
        left, middle, right = self._parts(palette(self.app))
        grid = Table.grid(expand=True)
        grid.add_column(justify='left', ratio=1, no_wrap=True)
        grid.add_column(justify='center', ratio=2, no_wrap=True)
        grid.add_column(justify='right', ratio=1, no_wrap=True)
        grid.add_row(left, middle, right)
        return grid

    @property
    def plain(self) -> str:
        return '   '.join(part.plain for part in self._parts(palette(self.app)) if part.plain)
