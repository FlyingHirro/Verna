"""The chat screen's right column (OpenCode style): conversation title, context, cost (this
turn's model rounds, see ``App.tui.cost``), model, effort, permission, engine, skills, plan,
services, changes and folder. Shown when the terminal is at least ``SIDE_MIN_WIDTH`` columns
wide; Ctrl+B toggles it.

``SidePanel.show(info)`` takes plain values (see ``VernaApp.side_info``) and draws them with
the theme's colours. A section listed in ``HIDDEN_WHEN_EMPTY`` is hidden when it has no lines.
"""
import json
import re
import time

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import Static

from App.tui.widgets import palette
from tools.services import notable

SIDE_MIN_WIDTH = 120
SECTIONS = ('title', 'context', 'cost', 'model', 'effort', 'permission', 'engine', 'skills', 'plan', 'services',
            'changes', 'folder')
HEADINGS = {
    'context': 'Context', 'cost': 'Cost', 'model': 'Model', 'effort': 'Effort', 'permission': 'Permission',
    'engine': 'Engine', 'skills': 'Skills', 'plan': 'Plan', 'services': 'Services', 'changes': 'Changes',
    'folder': 'Folder',
}
HIDDEN_WHEN_EMPTY = frozenset({'services'})
PLAN_MARKS = {'completed': '[x]', 'in_progress': '[>]'}
COMMAND_TOOLS = ('run_command', 'execute_code')
_SESSION_ID = re.compile(r'"session_id":\s*"([0-9a-f]{32})"')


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


def _clip(text, width) -> str:
    text = ' '.join(str(text).split())
    return text if len(text) <= width else text[:width - 1] + '…'


def _duration(seconds) -> str:
    seconds = max(0, int(seconds))
    return f'{seconds}s' if seconds < 60 else f'{seconds // 60}m {seconds % 60:02d}s'


def _last_notable(*texts) -> str:
    lines = [line.strip() for text in texts if isinstance(text, str) for line in text.splitlines()]
    return next((line for line in reversed(lines) if line and notable(line)), '')


class Services:
    """The running turn's background commands, read from the tool results the chat shows.

    A run_command/execute_code result with a ``session_id`` that is still ``running`` adds a
    service; a ``process_session`` result or a ``services`` entry (tools/services.py) that says
    ``running: false`` removes it, and ``services`` lines update its last error. Sessions end
    with their turn, so the chat clears this when a turn finishes.
    """

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.running = {}  # session id -> {'command', 'started', 'error'}

    def clear(self) -> None:
        self.running.clear()

    def observe(self, name: str, summary: str, detail: str) -> None:
        try:
            value = json.loads(detail)
        except (TypeError, ValueError):
            value = None
        data = value.get('data') if isinstance(value, dict) and 'result_version' in value else value
        now = self.clock()
        if not isinstance(data, dict):
            # A long result arrives cut short (not JSON); its session id and state lead it.
            match = _SESSION_ID.search(str(detail or '')[:400])
            if name in COMMAND_TOOLS and match and '"running": true' in str(detail)[:400]:
                self._add(match.group(1), summary or name, now, 0, '')
            return
        identity = data.get('session_id')
        if isinstance(identity, str):
            error = _last_notable(data.get('stdout'), data.get('stderr'))
            if name in COMMAND_TOOLS and data.get('running') is True:
                elapsed = data.get('elapsed_seconds')
                self._add(identity, summary or name, now, elapsed if isinstance(elapsed, (int, float)) else 0, error)
            elif name == 'process_session' and data.get('running') is False:
                self.running.pop(identity, None)
            elif name == 'process_session' and identity in self.running and error:
                self.running[identity]['error'] = error
        news = data.get('services')
        for item in news if isinstance(news, list) else []:
            if not isinstance(item, dict) or not isinstance(item.get('session_id'), str):
                continue
            identity = item['session_id']
            if item.get('running') is False:
                self.running.pop(identity, None)
                continue
            if identity not in self.running:
                self._add(identity, str(item.get('command') or 'command'), now, 0, '')
            lines = [str(line) for line in item.get('lines') or [] if str(line).strip()]
            if lines:
                self.running[identity]['error'] = lines[-1]

    def _add(self, identity, command, now, elapsed, error) -> None:
        command = str(command).strip().removeprefix('$ ')
        self.running[identity] = {'command': command or 'command', 'started': now - elapsed, 'error': error}

    def lines(self) -> list:
        now = self.clock()
        lines = []
        for service in self.running.values():
            lines.append(f"{_clip(service['command'], 22)} · {_duration(now - service['started'])}")
            if service['error']:
                lines.append('! ' + _clip(service['error'], 28))
        return lines


class SidePanel(VerticalScroll):
    can_focus = False

    def compose(self) -> ComposeResult:
        for name in SECTIONS:
            section = Static(id='side-' + name, classes='side-section')
            section.display = name not in HIDDEN_WHEN_EMPTY
            yield section

    def show(self, info: dict) -> None:
        colours = palette(self.app)
        title = Text(str(info.get('title') or 'New conversation'), style=f"bold {colours['foreground']}")
        self.query_one('#side-title', Static).update(title)
        for name in SECTIONS[1:]:
            value = info.get(name)
            section = self.query_one('#side-' + name, Static)
            if name in HIDDEN_WHEN_EMPTY:
                section.display = bool(value)
                if not value:
                    continue
            lines = value if isinstance(value, (list, tuple)) else [str(value if value not in (None, '') else '—')]
            text = Text()
            text.append(HEADINGS[name], style=f"bold {colours['foreground']}")
            for line in lines:
                text.append('\n' + str(line), style=colours['verna-muted'])
            section.update(text)
