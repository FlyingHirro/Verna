"""A turn's tool steps as one tree (``ToolGroup``) that folds to a summary line when the turn ends.

``tool_verb`` names each step by what it did (read, search, edit, run…); ``summary_text`` counts
them for the folded line; ``diff_counts`` gives an edit's ``+A −R``.
"""
from rich.text import Text
from textual.containers import Vertical

from App.tui.glyphs import g
from App.tui.widgets import Block, ToolLine, tool_title

VERBS = {
    'read_file': 'read', 'grep': 'search', 'glob': 'search', 'web_search': 'search',
    'edit_file': 'edit', 'write_file': 'edit', 'file_ops': 'edit',
    'run_command': 'run', 'execute_code': 'run', 'process_session': 'run',
}
PAST = {'read': 'read', 'search': 'searched', 'edit': 'edited', 'run': 'ran'}
TICK_SECONDS = 0.25  # How often running steps redraw their spinner and elapsed time.


def tool_verb(name) -> str:
    """'run_command' -> 'run'; an unknown tool -> the first word of its title, lower-cased."""
    name = str(name or 'tool')
    if name in VERBS:
        return VERBS[name]
    return (tool_title(name).split() or ['tool'])[0].lower()


def summary_text(steps) -> tuple:
    """('7 steps · read 3 · edited 2 · ran 2', failed) for ``steps`` = [(verb, state), ...]."""
    counts = {}
    other = 0
    for verb, _state in steps:
        if verb in PAST:
            counts[verb] = counts.get(verb, 0) + 1
        else:
            other += 1
    total = len(steps)
    parts = [f"{total} step{'s' if total != 1 else ''}"]
    parts += [f'{PAST[verb]} {n}' for verb, n in counts.items()]
    if other:
        parts.append(f'{other} other')
    failed = sum(1 for _verb, state in steps if state == 'error')
    return ' · '.join(parts), failed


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
        text, failed = summary_text(self.group.steps())
        line = Text(no_wrap=True, overflow='ellipsis')
        line.append(g('closed' if self.group.folded else 'open') + ' ', style=colours['verna-faint'])
        line.append(text, style=colours['verna-muted'])
        if failed:
            line.append(f' · {failed} failed', style=colours['error'])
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

    def add_line(self, line: ToolLine) -> ToolLine:
        if self.lines:
            self.lines[-1].last = False
            self.lines[-1].refresh()
        line.last = True
        line.group = self
        self.lines.append(line)
        self.mount(line)
        return line

    def steps(self) -> list:
        return [(tool_verb(line.tool), line.state) for line in self.lines]

    @property
    def failed(self) -> int:
        return summary_text(self.steps())[1]

    @property
    def summary_plain(self) -> str:
        text, failed = summary_text(self.steps())
        return text + (f' · {failed} failed' if failed else '')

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
