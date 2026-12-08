"""Glance (ctrl+g, ctrl+b): a sheet above the prompt with four columns: CONTEXT (meter, use,
cache, why the prompt was re-read), CHANGES (files changed in this conversation), RUNNING (the
turn's background commands, ``Services``) and SESSION (model, effort, permission, mode, skills,
engine, folder, version).

``glance_columns(info)`` turns ``VernaApp.side_info()`` into the columns' lines; ``GlanceSheet``
draws them with the theme's colours.
"""
import json
import re
import time

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import Static

from App.tui.bars import meter_text
from App.tui.widgets import palette
from tools.services import notable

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


def _clip(text, width) -> str:
    text = ' '.join(str(text).split())
    return text if len(text) <= width else text[:width - 1] + '…'


def _duration(seconds) -> str:
    from App.tui.cost import duration
    return duration(int(seconds))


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


COLUMNS = ('plan', 'context', 'changes', 'running', 'session')
STATE_LETTERS = {'added': 'A', 'created': 'A', 'new': 'A', 'deleted': 'D', 'removed': 'D'}


def _count_text(n) -> str:
    return f"{n} file{'s' if n != 1 else ''}" if isinstance(n, int) else '— files'


def plan_section(steps) -> tuple:
    """('PLAN  2/4', ['● done step', '◐ current step', '○ pending step']) for update_plan steps."""
    from App.tui.glyphs import g
    marks = {'completed': g('done'), 'in_progress': g('spinner')[0]}
    done = sum(1 for _step, status in steps if status == 'completed')
    return f'PLAN  {done}/{len(steps)}', [f"{marks.get(status, g('pending'))} {step}" for step, status in steps]


def glance_columns(info: dict) -> list:
    """[(title, lines)] for PLAN (when there is one), CONTEXT, CHANGES, RUNNING and SESSION."""
    return [(title, lines) for _name, title, lines in glance_sections(info)]


def glance_sections(info: dict) -> list:
    """[(name, title, lines)] behind ``glance_columns``; the name keys each section's widget."""
    used, maximum = info.get('used'), info.get('maximum')
    context = [meter_text(used, maximum) or '—']
    if isinstance(used, int) and isinstance(maximum, int) and maximum > 0:
        context.append(f'{used:,} of {maximum:,}')
    if info.get('cached') is not None:
        context.append(f"{info['cached']}% cached last round")
    context.append(f"re-read: {info['cache_miss']}" if info.get('cache_miss') else 'no re-reads')

    files = list(info.get('changes') or [])
    count = info.get('changes_count', len(files) if files else None)
    changes = []
    for state, path, added, removed in files[:8]:
        letter = STATE_LETTERS.get(str(state or '').lower(), str(state or 'M')[:1].upper() or 'M')
        line = f'{letter} {path}'
        if added is not None:
            line += f'  +{added} −{removed or 0}'
        changes.append(line)
    if len(files) > 8:
        changes.append(f'… {len(files) - 8} more')
    changes.append('d diff   u undo' if files or count else 'nothing changed')

    running = list(info.get('services') or []) or ['nothing now']

    skills = list(info.get('skills') or [])
    session = [' · '.join(p for p in (info.get('model'), info.get('backend')) if p) or '—',
               f"effort {info.get('effort') or 'default'}", f"permission {info.get('permission') or 'ask'}",
               f"{info.get('mode') or 'chat'} mode",
               *([f"memory {info['memory']}"] if info.get('memory') else []),
               f"{len(skills)} skill{'s' if len(skills) != 1 else ''} on" if skills else 'no skills on',
               f"engine {info.get('engine') or '—'}"]
    if info.get('folder'):
        session.append(str(info['folder']))
    if info.get('version'):
        session.append(f"verna {info['version']}")
    sections = []
    steps = list(info.get('plan') or [])
    if steps:
        sections.append(('plan', *plan_section(steps)))
    return sections + [('context', 'CONTEXT', context), ('changes', f'CHANGES  {_count_text(count)}', changes),
                       ('running', 'RUNNING', running), ('session', 'SESSION', session)]


class GlanceSheet(VerticalScroll):
    """A column at the right of the conversation: PLAN (while there is one), CONTEXT, CHANGES,
    RUNNING and SESSION, stacked. Hidden until ctrl+g / ctrl+b, or until a plan starts on a wide
    terminal; the prompt keeps focus while it is open."""

    can_focus = False

    def compose(self) -> ComposeResult:
        for name in COLUMNS:
            yield Static(id='glance-' + name, classes='glance-section')

    def show(self, info: dict) -> None:
        from App.tui.glyphs import g
        colours = palette(self.app)
        sections = {name: (title, lines) for name, title, lines in glance_sections(info)}
        current = g('spinner')[0] + ' '
        for name in COLUMNS:
            widget = self.query_one('#glance-' + name, Static)
            widget.display = name in sections
            if name not in sections:
                continue
            title, lines = sections[name]
            text = Text()
            text.append(title, style=colours['verna-faint'])
            for line in lines:
                style = colours['verna-muted']
                if name == 'changes' and line[:2] in ('A ', 'D ', 'M '):
                    style = colours['foreground']
                if name == 'plan' and line.startswith(current):
                    style = f"bold {colours['foreground']}"
                text.append('\n' + line, style=style)
            widget.update(text)
