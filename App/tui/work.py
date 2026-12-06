"""A turn's tool steps as one tree (``ToolGroup``) that folds to a summary line when the turn ends.

Each step is named by its tool (``tool_name``); ``result_fact`` pulls one short fact from its
result (lines read, entries listed, matches, exit code); ``short_path`` shows paths relative to
the session folder; ``summary_text`` counts the steps per tool for the folded line.
"""
import json
import re

from rich.text import Text
from textual.containers import Vertical

from App.tui.glyphs import g
from App.tui.widgets import Block, ToolLine

TICK_SECONDS = 0.25  # How often running steps redraw their spinner and elapsed time.
NAME_WIDTH_CAP = 14  # The tool-name column never grows past this...
NAME_WIDTH_MIN = 11  # ...and is at least this wide, so groups line up (len('run_command')).


def tool_name(name) -> str:
    """The name a step shows: 'run_command'; a namespaced 'mcp spotify_play' -> 'spotify_play'."""
    return str(name or '').strip().rsplit(' ', 1)[-1] or 'tool'


def _seconds(total: float) -> str:
    if total < 60:
        return f'{total:.1f}s'
    from App.tui.cost import duration
    return duration(total)


def summary_text(steps) -> tuple:
    """('7 steps · file_ops 5 · run_command 2 · 4.5s', failed, stopped) for [(name, state, seconds)];
    a step cut off by the end of the turn is 'stopped', not failed."""
    counts = {}
    for name, _state, _seconds_taken in steps:
        counts[name] = counts.get(name, 0) + 1
    total = len(steps)
    parts = [f"{total} step{'s' if total != 1 else ''}"]
    parts += [f'{name} {n}' for name, n in counts.items()]
    known = [s for _n, _st, s in steps if isinstance(s, (int, float))]
    if known:
        parts.append(_seconds(sum(known)))
    failed = sum(1 for _name, state, _s in steps if state == 'error')
    stopped = sum(1 for _name, state, _s in steps if state == 'stopped')
    return ' · '.join(parts), failed, stopped


def _plural(n: int, word: str, more: bool = False) -> str:
    return f"{n}{'+' if more else ''} {word}{'' if n == 1 else ('es' if word.endswith('ch') else 's')}"


def result_fact(name, args, detail) -> tuple:
    """(fact, tone) from a tool result: '212 lines', '3 files', '12 entries', '8 matches',
    'exit 0', 'running'... ('', '') when the result carries none (or arrived cut short)."""
    try:
        value = json.loads(detail) if isinstance(detail, str) else detail
    except (TypeError, ValueError):
        return '', ''
    if not isinstance(value, dict):
        return '', ''
    data = value.get('data') if 'result_version' in value else value
    if not isinstance(data, dict):
        return '', ''
    action = (args or {}).get('action') if isinstance(args, dict) else None
    more = bool(data.get('truncated'))
    if 'exit_code' in data or 'running' in data or 'timed_out' in data:
        if data.get('timed_out'):
            return 'timed out', 'error'
        if data.get('running'):
            return 'running', ''
        code = data.get('exit_code')
        if isinstance(code, int):
            return f'exit {code}', '' if code == 0 or data.get('exit_code_expected') else 'error'
        return '', ''
    if isinstance(data.get('files'), list):
        return _plural(len(data['files']), 'file'), ''
    if isinstance(data.get('map'), str) and isinstance(data.get('shown_definitions'), int):
        return _plural(data['shown_definitions'], 'definition'), ''
    if isinstance(data.get('text'), str):
        text = data['text']
        lines = text.count('\n') + (1 if text and not text.endswith('\n') else 0)
        return _plural(lines, 'line', more), ''
    if isinstance(data.get('entries'), list):
        total = data.get('total')
        count = total if isinstance(total, int) else len(data['entries'])
        word = 'entry' if action == 'list' else 'match'
        if word == 'entry':
            return f"{count}{'+' if more and not isinstance(total, int) else ''} {'entry' if count == 1 else 'entries'}", ''
        return _plural(count, word, more), ''
    return '', ''


def short_path(text: str, folder) -> str:
    r"""``text`` with the session folder taken off its paths ('C:\proj\src\a.js' -> 'src\a.js'; the
    folder itself -> '.'). Case-insensitive, either slash; a sibling like 'C:\projOld' is left alone."""
    folder = str(folder or '').rstrip('\\/')
    if not folder or not text:
        return text
    slash = '[' + re.escape('\\/') + ']'
    pattern = slash.join(re.escape(part) for part in re.split(slash, folder))
    text = re.sub(pattern + slash + r'(?=\S)', '', text, flags=re.IGNORECASE)
    return re.sub(pattern + r'(?=$|\s|,)', '.', text, flags=re.IGNORECASE)


def diff_counts(diff) -> tuple:
    """(added, removed) lines of a unified diff, headers left out."""
    added = removed = 0
    for line in str(diff or '').splitlines():
        if line.startswith(('+++', '---')):
            continue
        if line.startswith('+'):
            added += 1
        elif line.startswith('-'):
            removed += 1
    return added, removed


def mix(colour: str, background: str, share: float) -> str:
    """``colour`` laid over ``background`` at ``share`` (0..1) opacity, as #rrggbb."""
    a, b = colour.lstrip('#')[:6], background.lstrip('#')[:6]
    out = []
    for i in (0, 2, 4):
        x, y = int(a[i:i + 2], 16), int(b[i:i + 2], 16)
        out.append(round(x * share + y * (1 - share)))
    return '#' + ''.join(f'{v:02x}' for v in out)


class GroupSummary(Block):
    """The folded group's one line: ``▸ 7 steps · read 3 · …`` (``▾`` when open)."""

    def __init__(self, group, **kwargs):
        super().__init__(classes='group-summary', **kwargs)
        self.group = group

    def content(self, colours):
        text, failed, stopped = summary_text(self.group.steps())
        line = Text(no_wrap=True, overflow='ellipsis')
        line.append(g('closed' if self.group.folded else 'open') + ' ', style=colours['verna-faint'])
        line.append(text, style=colours['verna-muted'])
        if failed:
            line.append(f' · {failed} failed', style=colours['error'])
        if stopped:
            line.append(f' · {stopped} stopped', style=colours['verna-faint'])
        return line

    def on_click(self) -> None:
        self.group.toggle()


class ToolGroup(Vertical):
    """Consecutive tool steps of a turn. Running steps tick; ``fold`` collapses the group to
    its summary line (the turn ended); ``toggle`` opens / closes it again."""

    DEFAULT_CSS = 'ToolGroup { height: auto; }'

    def __init__(self, **kwargs):
        super().__init__(classes='tool-group', **kwargs)
        self.lines = []
        self.folded = False
        self.ended = False
        self.summary = GroupSummary(self)
        self._timer = None

    def start(self) -> None:
        """Right after the group is mounted: its (hidden) summary line goes first."""
        self.summary.display = False
        self.mount(self.summary)

    def on_mount(self) -> None:
        self._timer = self.set_interval(TICK_SECONDS, self._tick)

    @property
    def name_width(self) -> int:
        """The tool-name column: the longest name in the group, capped."""
        longest = max((len(tool_name(line.tool)) for line in self.lines), default=0)
        return min(NAME_WIDTH_CAP, max(NAME_WIDTH_MIN, longest))

    def add_line(self, line: ToolLine) -> ToolLine:
        widened = len(tool_name(line.tool)) > self.name_width and self.name_width < NAME_WIDTH_CAP
        if self.lines:
            self.lines[-1].last = False
            self.lines[-1].refresh()
        if widened:
            for other in self.lines:
                other.refresh()
        line.last = True
        line.group = self
        self.lines.append(line)
        self.mount(line)
        return line

    def steps(self) -> list:
        return [(tool_name(line.tool), 'stopped' if line.state == 'error' and line.reason == 'cancelled' else line.state,
                 line.duration) for line in self.lines]

    @property
    def failed(self) -> int:
        return summary_text(self.steps())[1]

    @property
    def summary_plain(self) -> str:
        text, failed, stopped = summary_text(self.steps())
        return text + (f' · {failed} failed' if failed else '') + (f' · {stopped} stopped' if stopped else '')

    def _tick(self) -> None:
        running = [line for line in self.lines if line.state == 'running']
        for line in running:
            line.refresh()
        if not running and self.ended and self._timer is not None:
            self._timer.stop()
            self._timer = None

    def _show_steps(self, visible: bool) -> None:
        for child in self.children:
            if child is not self.summary:
                child.display = visible

    def fold(self) -> None:
        self.ended = True
        self.folded = True
        self.summary.display = True
        self._show_steps(False)
        self.summary.refresh()

    def toggle(self) -> None:
        self.ended = True
        self.folded = not self.folded
        self.summary.display = True
        self._show_steps(not self.folded)
        self.summary.refresh()
