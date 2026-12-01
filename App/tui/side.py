"""The chat screen's right column (OpenCode style): conversation title, context, cost (this
turn's model rounds, see ``App.tui.cost``), model, effort, permission, engine, skills, plan,
changes and folder. Shown when the terminal is at least ``SIDE_MIN_WIDTH`` columns wide;
Ctrl+B toggles it.

``SidePanel.show(info)`` takes plain values (see ``VernaApp.side_info``) and draws them with
the theme's colours.
"""
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import Static

from App.tui.widgets import palette

SIDE_MIN_WIDTH = 120
SECTIONS = ('title', 'context', 'cost', 'model', 'effort', 'permission', 'engine', 'skills', 'plan', 'changes', 'folder')
HEADINGS = {
    'context': 'Context', 'cost': 'Cost', 'model': 'Model', 'effort': 'Effort', 'permission': 'Permission',
    'engine': 'Engine', 'skills': 'Skills', 'plan': 'Plan', 'changes': 'Changes', 'folder': 'Folder',
}
PLAN_MARKS = {'completed': '[x]', 'in_progress': '[>]'}


def context_lines(used, maximum) -> list:
    """['8,192 tokens', '25% used', '32,768 max'] (what is known)."""
    lines = []
    lines.append(f'{used:,} tokens' if isinstance(used, int) else '— tokens')
    if isinstance(used, (int, float)) and isinstance(maximum, (int, float)) and maximum > 0:
        lines.append(f'{round(100 * used / maximum)}% used')
    if isinstance(maximum, int) and maximum > 0:
        lines.append(f'{maximum:,} max')
    return lines


def short_folder(folder: str, width: int = 28) -> str:
    """'C:\\Users\\me\\code\\verna' -> '…\\code\\verna' when longer than ``width``."""
    text = str(folder)
    if len(text) <= width:
        return text
    parts = text.replace('/', '\\').rstrip('\\').split('\\')
    for keep in (2, 1):
        short = '…\\' + '\\'.join(parts[-keep:])
        if len(short) <= width:
            return short
    return '…' + text[-(width - 1):]


def plan_lines(steps) -> list:
    if not steps:
        return ['—']
    done = sum(1 for _step, status in steps if status == 'completed')
    lines = [f'{done}/{len(steps)} done']
    for step, status in steps[:8]:
        lines.append(f"{PLAN_MARKS.get(status, '[ ]')} {step}")
    if len(steps) > 8:
        lines.append(f'… {len(steps) - 8} more')
    return lines


class SidePanel(VerticalScroll):
    can_focus = False

    def compose(self) -> ComposeResult:
        for name in SECTIONS:
            yield Static(id='side-' + name, classes='side-section')

    def show(self, info: dict) -> None:
        colours = palette(self.app)
        title = Text(str(info.get('title') or 'New conversation'), style=f"bold {colours['foreground']}")
        self.query_one('#side-title', Static).update(title)
        for name in SECTIONS[1:]:
            value = info.get(name)
            lines = value if isinstance(value, (list, tuple)) else [str(value if value not in (None, '') else '—')]
            text = Text()
            text.append(HEADINGS[name], style=f"bold {colours['foreground']}")
            for line in lines:
                text.append('\n' + str(line), style=colours['verna-muted'])
            self.query_one('#side-' + name, Static).update(text)
