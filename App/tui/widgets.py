"""Widgets of the full-screen app: the prompt input and the chat transcript blocks.

Transcript blocks draw themselves in ``render()`` with the current theme's colours, so a
theme switch recolours what is already on screen. Each has ``plain`` (its text) for tests.
"""
import time

from rich.console import Group
from rich.style import Style
from rich.table import Table
from rich.text import Text
from textual import events
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.widget import Widget
from textual.widgets import Markdown, TextArea

from App.cli.render import _one_line, _result_error, parse_args, tool_ok
from App.tui.cost import cached_share

# Fallbacks for the theme variables the screens read (see VernaApp.get_theme_variable_defaults).
PALETTE = {
    'verna-ver': '#8a90a3',   # Home wordmark (removed with the logo).
    'verna-na': '#e9e7e2',
    'verna-text': '#e9e7e2',
    'verna-muted': '#aaaeb9',
    'verna-faint': '#8a90a3',
    'verna-dock': '#1e2229',
    'verna-sheet': '#20252e',
    'verna-highlight': '#282e38',
    'mode-chat': '#acbafa',
    'mode-auto': '#8fc9ae',
    'mode-plan': '#dcc28b',
    'diff-add': '#a8dec0',
    'diff-del': '#f3b8b8',
}
_THEME_FALLBACKS = {
    'primary': '#acbafa',
    'secondary': '#acbafa',
    'success': '#8fc9ae',
    'warning': '#dcc28b',
    'error': '#ed9d9d',
    'foreground': '#e9e7e2',
    'background': '#181b20',
    'panel': '#282e38',
}
SPINNER = '⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏'
SPIN_SECONDS = 0.08
FLUSH_SECONDS = 0.05      # Streamed answer text reaches the Markdown widget at most 20 times a second.
BLOCK_LINES = 12          # Lines of command output / diff shown before Ctrl+O expands the block.
BLOCK_MAX_LINES = 400     # Lines kept when expanded.
QUEUED_TEXT = 'Queued behind another request…'
NEWLINE_KEYS = frozenset({'shift+enter', 'ctrl+j', 'alt+enter'})
NARROW_WIDTH = 100        # Below this many columns: one-glyph gutter, trimmed ribbon, stacked Glance.
GUTTER_WIDTH = 6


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


COMMAND_ARGS = {'model': '[name|unload]', 'effort': '[level]', 'permissions': '[level]',
                'resume': '[id]', 'rename': '<title>', 'auto': '<task>', 'skill': '<name>'}
COMMAND_EXTRA_HELP = {'skills': 'List skills, or turn one on or off',
                      'skill': 'Activate or release a skill'}


def command_entries() -> list[tuple[str, str, str]]:
    """(name, argument hint, description) for every slash command the prompt accepts.

    The command tables are imported lazily: ``App.tui.palette`` and ``App.tui.app`` import
    this module.
    """
    from App.cli import commands
    from App.tui.app import TUI_COMMAND_HELP
    from App.tui.palette import DESCRIPTIONS
    by_name = {}
    for name in set(commands.COMMANDS) | set(commands.PASSTHROUGH):
        by_name[name] = (COMMAND_ARGS.get(name, ''),
                         DESCRIPTIONS.get(name) or COMMAND_EXTRA_HELP.get(name, ''))
    for name, args, what in TUI_COMMAND_HELP:  # The app's own commands win.
        by_name[name] = (args, what.split(' (')[0])
    return [(name, args, what) for name, (args, what) in sorted(by_name.items())]


class CommandHints(Widget):
    """Slash-command autofill: the commands matching the typed token, above the prompt.

    Shown while a slash token is still being typed and hidden once it is a whole command (nothing
    left to complete, so Tab and the list both step out of the way). Up/Down move the highlight
    (the panel slides one row at a time when it leaves the shown rows, never a press early); Enter
    or Tab accepts the highlighted one, and Enter sends a command that is already complete.
    """

    DEFAULT_CSS = 'CommandHints { height: auto; }'
    MAX_LINES = 8
    RESERVE = 1          # Rows kept for the '… N more' line when the list is longer.

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.entries = command_entries()
        self.token = ''
        self.candidates = []
        self.selected = 0
        self.display = False

    @property
    def visible(self) -> bool:
        return bool(self.display and self.candidates)

    def show_for(self, text: str) -> None:
        """Match the slash token at the start of the prompt; hide on plain text or whole commands.

        Leading blanks are not typing (``commands.dispatch`` strips them too), so ' /st' still
        lists commands. A token that is already a command name hides the list, which is what Tab
        leaves behind and what typing the last letter does.
        """
        line = str(text or '').lstrip()
        if not line.startswith('/'):
            self.hide()
            return
        self.token = line[1:].split(' ', 1)[0].lower()
        if any(entry[0] == self.token for entry in self.entries):
            self.hide()
            return
        # Commands you can type start with what you typed; a substring match only counts when
        # nothing prefixes, so '/st' is status, not history.
        prefix = [entry for entry in self.entries if entry[0].startswith(self.token)]
        self.candidates = prefix or [entry for entry in self.entries
                                     if self.token in entry[0] or self.token in entry[1]]
        if not self.candidates:
            self.hide()
            return
        self.selected = min(self.selected, len(self.candidates) - 1)
        self.display = True
        self.refresh()

    def hide(self) -> None:
        self.candidates = []
        self.selected = 0
        self.display = False

    def move(self, delta: int) -> None:
        """Move the highlight, wrapping around the list."""
        if self.candidates:
            self.selected = (self.selected + delta) % len(self.candidates)
            self.refresh()

    def room(self) -> int:
        """Rows inside the panel (border and padding excluded), or the size it will be measured to."""
        room = self.content_region.height
        return room if room > 0 else self.MAX_LINES + self.RESERVE

    def rows(self) -> int:
        """Rows shown at once: what fits, less ``RESERVE`` when there are more commands than that.

        Derived from the panel's real height, so a short terminal shows fewer rows instead of
        clipping the highlight off-screen.
        """
        room = self.room()
        total = len(self.candidates)
        if total <= room:
            return total
        return max(1, min(self.MAX_LINES, room - self.RESERVE))

    def window(self) -> tuple[int, int]:
        """The shown slice, sliding one row at a time so the highlight is always on screen.

        Rows stay put while the highlight is inside them; the press that lands on the next
        command past the last shown row slides the list by exactly one row.
        """
        total = len(self.candidates)
        rows = self.rows()
        if total <= rows:
            return 0, total
        start = max(0, min(self.selected - rows + 1, total - rows))
        return start, start + rows

    def chosen(self):
        return self.candidates[self.selected] if self.candidates else None

    def pending(self) -> bool:
        """True when the highlighted command is longer than the typed token: worth completing."""
        entry = self.chosen()
        return entry is not None and entry[0] != self.token

    def accept(self, text: str) -> str:
        """``text`` with the typed token replaced by the highlighted command (args get a space)."""
        entry = self.chosen()
        if entry is None:
            return str(text or '')
        name, args, _what = entry
        line, *rest = str(text or '').split('\n')
        return '\n'.join(['/' + name + (' ' if args else '') + line[1 + len(self.token):], *rest])

    def content(self, colours):
        start, stop = self.window()
        shown = self.candidates[start:stop]
        if not shown:  # Textual renders hidden widgets too; an empty box draws nothing.
            return Text()
        width = max(len('/' + name + (' ' + args if args else '')) for name, args, _what in shown) + 2
        row_width = self.content_region.width or width + 12
        room = row_width - 2 - width  # Space left for the description: it truncates, never wraps.
        # A solid bar, not just a brighter word: the theme's own background on its secondary colour.
        bar = Style(color=colours['background'], bgcolor=colours['secondary'], bold=True)
        block = Text(no_wrap=True, overflow='ellipsis')
        for index, (name, args, what) in enumerate(shown):
            if index:
                block.append('\n')
            selected = start + index == self.selected
            label = '/' + name + ((' ' + args) if args else '')
            description = _one_line(what, room) if room > 0 else ''
            if selected:
                block.append(('> ' + label.ljust(width) + description).ljust(row_width)[:row_width],
                             style=bar)
                continue
            block.append('  ', style=colours['verna-muted'])
            block.append(label.ljust(width), style=colours['secondary'])
            if description:
                block.append(description, style=colours['verna-muted'])
        hidden = len(self.candidates) - len(shown)
        if hidden:
            block.append('\n  ' + f'… {hidden} more', style=f"italic {colours['verna-muted']}")
        return block

    def render(self):
        return self.content(palette(self.app))

    @property
    def plain(self) -> str:
        return self.content(palette(self.app)).plain


class PromptInput(TextArea):
    """The message box: Enter sends (``Submitted``); the text stays until the app clears it.

    While the command autofill is open, Up/Down move its highlight, Enter completes the
    highlighted command instead of sending, and Esc closes it. Tab completes it too: the app
    only cycles the turn modes while this box is empty."""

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

    hints: 'CommandHints | None' = None

    def _at_word_start(self) -> bool:
        row, column = self.cursor_location
        if column == 0:
            return True
        line = self.document.get_line(row)
        return column <= len(line) and line[column - 1].isspace()

    def on_mount(self) -> None:
        super().on_mount()
        self.hints = next(iter(self.screen.query(CommandHints)), None)
        self.sync_hints()

    def sync_hints(self) -> None:
        """Show the commands matching what is typed."""
        if self.hints is not None:
            self.hints.show_for(self.text)

    def on_text_area_changed(self, event) -> None:
        self.sync_hints()

    def complete(self) -> None:
        """Rewrite the typed slash token as the highlighted command."""
        hints = self.hints
        if hints is None:
            return
        result = self.replace(hints.accept(self.text), (0, 0), self.document.end)
        self.move_cursor(result.end_location)
        self.sync_hints()

    def autofill(self) -> bool:
        """Tab while a prompt is being typed: complete the highlighted command.

        True when the box has text, so the app leaves the turn mode alone. A list closed with
        Esc opens again; plain text has nothing to complete, but the key is still consumed.
        """
        if not self.text.strip():
            return False
        hints = self.hints
        if hints is not None:
            if not hints.visible:
                hints.show_for(self.text)
            if hints.pending():
                self.complete()
        return True

    async def _on_key(self, event: events.Key) -> None:
        hints = self.hints
        if hints is not None and hints.visible:
            if event.key == 'escape':
                hints.hide()
                event.stop()
                event.prevent_default()
                return
            if event.key in ('up', 'down'):
                hints.move(1 if event.key == 'down' else -1)
                event.stop()
                event.prevent_default()
                return
            if event.key == 'enter' and hints.pending():
                event.stop()
                event.prevent_default()
                self.complete()
                return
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
    """``◐ thinking…`` while the model reasons, then ``∴ thought for Ns  ctrl+t to read``; click /
    Ctrl+T shows the reasoning text."""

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
        from App.tui.glyphs import g
        faint, muted = colours['verna-faint'], colours['verna-muted']
        line = Text(no_wrap=True, overflow='ellipsis')
        if self.done:
            line.append(f"{g('thought')} thought for {self.seconds}s", style=faint)
            if self.text.strip():
                line.append('  ctrl+t to read' if not self.expanded else '  ctrl+t to hide', style=faint)
        else:
            spinner = g('spinner')
            line.append(spinner[self._frame // 3 % len(spinner)] + ' ', style=colours['primary'])
            line.append('thinking…', style=faint)
        if self.expanded and self.text.strip():
            return Group(line, Text(self.text.strip(), style=muted))
        return line


class Receipt(Block):
    """The line closing a finished turn, right-aligned: '24s · 3 rounds · 18.2k tokens · 88% cached'."""

    def __init__(self, text: str, **kwargs):
        super().__init__(**kwargs)
        self.text = text

    def content(self, colours):
        return Text(self.text, style=colours['verna-faint'], justify='right', no_wrap=True, overflow='ellipsis')


class ToolLine(Block):
    """One step of a tool group: ``├ read   src/app.py   0.4s`` (verb column, target, time on the
    right). Running: a spinner and the elapsed time. Failed: ``✗`` and the reason on a second line.
    ``last`` (set by the group) draws ``└`` instead of ``├``."""

    VERB_WIDTH = 7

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
        self.pending_block = None   # (kind, title, body) mounted on the first expand.
        self.counts = None          # (added, removed) of an edit's diff.
        self.last = True
        self.group = None
        self.started = time.monotonic()

    def finish(self, status, duration=None, detail=None) -> None:
        ok = tool_ok(status)
        self.state = 'ok' if ok else 'error'
        self.duration = duration
        self.detail = self.summary if detail is None else detail
        if not ok:
            reason = _one_line(_result_error(detail)) if detail not in (None, self.summary) else ''
            self.reason = reason or str(status)
        self.refresh(layout=True)

    @property
    def verb(self) -> str:
        from App.tui.work import tool_verb
        return tool_verb(self.tool)

    def _branch(self) -> str:
        from App.tui.glyphs import g
        return g('last') if self.last else g('branch')

    def _target(self) -> str:
        target = self.summary
        if self.counts is not None:
            target += f' +{self.counts[0]} −{self.counts[1]}'
        return target

    def _time(self) -> str:
        from App.tui.glyphs import g
        if self.state == 'running':
            spinner = g('spinner')
            elapsed = time.monotonic() - self.started
            return f'{spinner[int(elapsed / 0.25) % len(spinner)]} {int(elapsed)}s'
        return f'{self.duration:.1f}s' if isinstance(self.duration, (int, float)) else ''

    @property
    def plain(self) -> str:
        from App.tui.glyphs import g
        head = f'{self._branch()} {self.verb}'
        if self.state == 'error':
            head += ' ' + g('fail')
        text = head + (' ' + self._target() if self._target() else '')
        if self.state == 'ok' and isinstance(self.duration, (int, float)):
            text += f' {self.duration:.1f}s'
        if self.state == 'error' and self.reason:
            text += '\n' + self.reason
        return text

    def content(self, colours):
        from App.tui.glyphs import g
        left = Text(no_wrap=True, overflow='ellipsis')
        left.append(self._branch() + ' ', style=colours['verna-faint'])
        failed = self.state == 'error'
        verb = (self.verb + (' ' + g('fail') if failed else '')).ljust(self.VERB_WIDTH)
        left.append(verb + ' ', style=colours['error'] if failed else colours['verna-muted'])
        left.append(self.summary, style=colours['foreground'])
        if self.counts is not None:
            left.append(f'  +{self.counts[0]}', style=colours['diff-add'])
            left.append(f' −{self.counts[1]}', style=colours['diff-del'])
        right = Text(self._time(), style=colours['primary'] if self.state == 'running' else colours['verna-faint'],
                     no_wrap=True)
        grid = Table.grid(expand=True)
        grid.add_column(ratio=1, no_wrap=True)
        grid.add_column(justify='right', no_wrap=True)
        grid.add_row(left, right)
        if failed and self.reason:
            rail = '  ' if self.last else g('pipe') + ' '
            reason = Text(no_wrap=True, overflow='ellipsis')
            reason.append(rail + '  ', style=colours['verna-faint'])
            reason.append(self.reason, style=colours['error'])
            return Group(grid, reason)
        return grid


class ToolBlock(Block):
    """A command's output or a diff. ``preview`` lines show while collapsed (in a tool group a
    diff shows its first 3 changed lines; a ``!command`` shows 12); click or Ctrl+O expands."""

    def __init__(self, kind: str, title: str, body: str, ok: bool = True, *, preview: int = BLOCK_LINES,
                 show_title: bool = True, **kwargs):
        super().__init__(classes='-ok' if ok else '-error', **kwargs)
        self.kind = kind
        self.title = title
        self.preview = preview
        self.show_title = show_title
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
        from App.tui.work import mix
        if line.startswith('+'):
            return f"{colours['diff-add']} on {mix(colours['diff-add'], colours['background'], 0.08)}"
        if line.startswith('-'):
            return f"{colours['diff-del']} on {mix(colours['diff-del'], colours['background'], 0.08)}"
        return colours['verna-muted']

    def _collapsed(self) -> tuple:
        """(lines shown, how many more) while collapsed. A diff previews its changed lines."""
        if self.kind == 'diff' and not self.show_title:
            changes = [l for l in self.lines if l.startswith(('+', '-')) and not l.startswith(('+++', '---'))]
            return changes[:self.preview], max(0, len(changes) - self.preview)
        shown = self.lines[:self.preview]
        return shown, len(self.lines) - len(shown)

    def content(self, colours):
        parts = []
        if self.show_title:
            parts.append(Text(self.title, style=f"bold {colours['foreground']}", no_wrap=True, overflow='ellipsis'))
        if self.expanded:
            shown, hidden = self.lines, 0
        else:
            shown, hidden = self._collapsed()
        for line in shown:
            parts.append(Text(line, style=self._line_style(line, colours), no_wrap=True, overflow='ellipsis'))
        if hidden > 0:
            more = f'… {hidden} more lines   ctrl+o' if not self.show_title else f'… {hidden} more lines (ctrl+o)'
            parts.append(Text(more, style=f"italic {colours['verna-faint']}"))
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


class Gutter(Block):
    """A turn's speaker label: ``you`` / ``verna`` right-aligned, or one glyph when narrow."""

    def __init__(self, speaker: str, **kwargs):
        super().__init__(classes='gutter', **kwargs)
        self.speaker = speaker
        self.narrow = False

    @property
    def label(self) -> str:
        from App.tui.glyphs import g
        if self.narrow:
            return g('you') if self.speaker == 'you' else g('mark')
        return self.speaker.rjust(GUTTER_WIDTH)

    def content(self, colours):
        colour = colours['verna-muted'] if self.speaker == 'you' else colours['primary']
        return Text(self.label, style=colour, no_wrap=True)


class Turn(Horizontal):
    """One speaker's stretch of the conversation: the gutter, then the blocks in ``body``.

    The gutter and body are mounted by ``Transcript.new_turn`` right after the turn itself, so
    blocks can be mounted into ``body`` at once (a widget must be attached before it takes
    children)."""

    def __init__(self, speaker: str, **kwargs):
        super().__init__(classes='turn', **kwargs)
        self.speaker = speaker
        self.speaker_gutter = Gutter(speaker)
        self.body = Vertical(classes='turn-body')

    @property
    def gutter_text(self) -> str:
        return self.speaker_gutter.label

    def set_narrow(self, narrow: bool) -> None:
        self.speaker_gutter.narrow = narrow
        self.set_class(narrow, '-narrow')
        self.speaker_gutter.refresh(layout=True)


class Transcript(VerticalScroll):
    """The conversation: user blocks, answers, thinking, tools, plans and status notes."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._answer = None
        self._thinking = None
        self._running_tools = {}       # tool key -> its running ToolLines, oldest first
        self._flush_due = False
        self.last_tool = None
        self.narrow = False
        self._turn = None              # The newest Turn.
        self._group = None             # The tool group new steps join (None after text or thinking).
        self._turn_groups = []         # Groups of the running turn, folded when it ends.

    def on_mount(self) -> None:
        self.anchor()  # Follow new content until the user scrolls up.

    def new_turn(self, speaker: str) -> Turn:
        turn = Turn(speaker)
        self.mount(turn)
        turn.mount(turn.speaker_gutter, turn.body)
        turn.set_narrow(self.narrow)
        self._turn = turn
        return turn

    def current_turn(self, speaker: str) -> Turn:
        """The newest turn when it is ``speaker``'s and nothing was mounted after it, else a new one."""
        turn = self._turn
        children = list(self.children)
        if turn is None or turn.speaker != speaker or not children or children[-1] is not turn:
            turn = self.new_turn(speaker)
        return turn

    def verna_body(self) -> Vertical:
        return self.current_turn('verna').body

    def set_narrow(self, narrow: bool) -> None:
        self.narrow = narrow
        for turn in self.query(Turn):
            turn.set_narrow(narrow)

    def _add(self, widget):
        self.verna_body().mount(widget)
        return widget

    def _add_unturned(self, widget):
        widget.add_class('unturned')
        self.mount(widget)
        return widget

    @staticmethod
    def _mount_after(widget, anchor) -> None:
        anchor.parent.mount(widget, after=anchor)

    def _close_answer(self) -> None:
        if self._answer is not None:
            self._answer.flush()
            self._answer = None

    # --- user / answer -------------------------------------------------------

    def add_user(self, text: str) -> UserMessage:
        self.end_turn()
        self.anchor()
        message = UserMessage(text)
        self.new_turn('you').body.mount(message)
        return message

    def answer_delta(self, text: str) -> None:
        if not text:
            return
        self.thinking_done()
        if self._answer is None:
            self._group = None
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
            self._group = None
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

    def _tool_group(self):
        """The group a new step joins: the open one if it is still the newest block, else a new one."""
        from App.tui.work import ToolGroup
        body = self.verna_body()
        group = self._group
        children = list(body.children)
        if group is None or not children or children[-1] is not group:
            group = ToolGroup()
            body.mount(group)
            group.start()
            self._group = group
            self._turn_groups.append(group)
        return group

    def tool_start(self, name: str, summary: str = '', args=None, *, key=None) -> ToolLine:
        self.thinking_done()
        self._close_answer()
        line = self._tool_group().add_line(ToolLine(name, summary, args))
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
            line = self._tool_group().add_line(ToolLine(name, summary))
        block = tool_block(line.args, detail)
        if block is not None:
            kind, title, body = block
            if kind == 'diff':
                from App.tui.work import diff_counts
                line.counts = diff_counts(body)
                line.block = ToolBlock(kind, title, body, ok=tool_ok(status), preview=3, show_title=False)
                self._mount_after(line.block, line)
            elif body.strip() or kind == 'output':
                line.pending_block = (kind, title, body or '(no output)')
        line.finish(status, duration, detail)
        self.last_tool = line
        return line

    def expand_last_tool(self) -> bool:
        line = self.last_tool
        if line is None:
            return False
        if line.block is None:
            if line.pending_block is not None:
                kind, title, body = line.pending_block
            elif line.detail and line.detail != line.summary:
                kind, title, body = 'output', tool_title(line.tool), str(line.detail)
            else:
                return False
            line.block = ToolBlock(kind, title, body, ok=line.state != 'error', preview=0, show_title=False)
            self._mount_after(line.block, line)
        line.block.toggle()
        return True

    def toggle_newest(self) -> bool:
        """Ctrl+O: while a group is live, expand its newest step's output; else open / close the
        newest group."""
        from App.tui.work import ToolGroup
        if self._group is not None:
            return self.expand_last_tool()
        groups = list(self.query(ToolGroup))
        if not groups:
            return self.expand_last_tool()
        groups[-1].toggle()
        return True

    def plan(self, steps) -> PlanChecklist:
        self.thinking_done()
        self._close_answer()
        children = list(self.verna_body().children)
        if children and isinstance(children[-1], PlanChecklist):
            children[-1].set_steps(steps)
            return children[-1]
        return self._add(PlanChecklist(steps))

    def receipt(self, text: str) -> Receipt:
        self._close_answer()
        return self._add(Receipt(text))

    def status(self, text: str, tone: str = 'muted') -> StatusNote:
        self._close_answer()
        return self._add(StatusNote(text, tone))

    def command_output(self, text: str) -> CommandOutput:
        self._close_answer()
        self.anchor()
        return self._add_unturned(CommandOutput(text))

    def shell_output(self, command: str, output: str, code: int) -> ToolBlock:
        """A ``!command`` and its output as a bordered block (Ctrl+O / click expands it)."""
        self._close_answer()
        self.anchor()
        block = self._add_unturned(ToolBlock('output', f'$ {command}', output or '(no output)', ok=code == 0))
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
        for group in self._turn_groups:
            if not group.ended:
                group.fold()
        self._turn_groups = []
        self._group = None


class StatusBar(Widget):
    """Footer: spinner + ``esc interrupt`` while busy, ``ctx used/max (pct%) · N% cached ·
    rate tok/s`` (the cached share is the last model round's), ``ctrl+p commands``."""

    DEFAULT_CSS = 'StatusBar { height: 1; }'

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.busy = False
        self.interrupting = False
        self.task_status = None
        self.used = None
        self.maximum = None
        self.rate = None
        self.cached = None  # The last model round's share of its prompt the server reused (%).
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

    def set_round(self, data: dict) -> None:
        """A finished model round (the core's 'round' event): show how much of it was cached."""
        self.cached = cached_share(data)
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
            if self.cached is not None:
                middle.append(f' · {self.cached}% cached', style=muted)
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
