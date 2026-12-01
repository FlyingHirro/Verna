"""The chat screen's top line (``Ribbon``: title, model, context meter, cache or live rate) and
every screen's bottom line (``HintLine``: the mode, what is happening, the keys that work now).
"""
from rich.console import Group
from rich.table import Table
from rich.text import Text
from textual.widget import Widget

from App.tui.glyphs import g
from App.tui.widgets import palette

METER_CELLS = 10
HOME_KEYS = '@ file   ! shell   / command'
CHAT_KEYS = '/ finder   ctrl+g glance'
WORKING_KEYS = 'esc stop   ctrl+t thinking   ctrl+o expand'
NOTES = {'queued': 'sends when this turn ends', 'behind': 'queued behind another request',
         'interrupting': 'interrupting…'}


def meter(used, maximum, cells: int = METER_CELLS) -> tuple:
    """(filled cells, percent) of the context window; (0, None) when unknown."""
    if not isinstance(used, (int, float)) or not isinstance(maximum, (int, float)) or maximum <= 0:
        return 0, None
    share = max(0.0, min(1.0, used / maximum))
    return round(cells * share), round(100 * share)


def meter_text(used, maximum, cells: int = METER_CELLS) -> str:
    """'▰▰▰▰▱▱▱▱▱▱ 41%', or '' when the window is unknown."""
    filled, pct = meter(used, maximum, cells)
    if pct is None:
        return ''
    return g('meter_on') * filled + g('meter_off') * (cells - filled) + f' {pct}%'


def ribbon_right(model, backend, used, maximum, *, cached, rate, generating, narrow) -> str:
    """The ribbon's right side as plain text (the widget colours the same parts)."""
    return '   '.join(text for text, _role in _ribbon_parts(model, backend, used, maximum, cached=cached,
                                                            rate=rate, generating=generating, narrow=narrow))


def _ribbon_parts(model, backend, used, maximum, *, cached, rate, generating, narrow) -> list:
    parts = []
    if not narrow:
        label = ' · '.join(p for p in (model, backend) if p)
        if label:
            parts.append((label, 'muted'))
    gauge = meter_text(used, maximum)
    if gauge:
        parts.append((gauge, 'meter'))
    if not narrow:
        if generating and isinstance(rate, (int, float)):
            parts.append((f'{rate:g} tok/s', 'muted'))
        elif not generating and cached is not None:
            parts.append((f'{cached}% cached', 'muted'))
    return parts


def hint_parts(mode: str, state: str, screen: str, keys=()) -> tuple:
    """(mode word, state note, keys) for the bottom line."""
    if state == 'waiting':
        return 'waiting on you', '', '   '.join(f'{key} {label}' for key, label in keys)
    if state == 'interrupting':
        return mode, NOTES['interrupting'], 'esc give up'
    if state in ('working', 'queued', 'behind'):
        note = NOTES.get(state) or ('reads only' if mode == 'plan' else '')
        return mode, note, WORKING_KEYS
    note = 'reads only' if mode == 'plan' else 'tab to switch'
    return mode, note, HOME_KEYS if screen == 'home' else CHAT_KEYS


def _step_mark(status) -> str:
    if status == 'completed':
        return g('done')
    if status == 'in_progress':
        return g('spinner')[0]
    return g('pending')


def strip_text(steps, width: int) -> str:
    """'plan  ● A   ◐ B   ○ C' with '2/4' right-aligned, exactly ``width`` columns. Too long:
    the done steps become 'N done', then the line is cut with '…'."""
    done = sum(1 for _step, status in steps if status == 'completed')
    right = f'{done}/{len(steps)}'
    avail = max(1, width - len(right) - 2)
    items = [f'{_step_mark(status)} {step}' for step, status in steps]
    left = 'plan  ' + '   '.join(items)
    if len(left) > avail and done:
        rest = [f'{_step_mark(status)} {step}' for step, status in steps if status != 'completed']
        left = 'plan  ' + '   '.join([f'{done} done', *rest])
    if len(left) > avail:
        left = left[:avail - 1] + '…'
    return left + ' ' * (width - len(left) - len(right)) + right


class PlanStrip(Widget):
    """One line above the prompt while a plan runs: its steps and how many are done."""

    DEFAULT_CSS = 'PlanStrip { height: 1; }'

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.steps = []

    def show(self, steps) -> None:
        self.steps = list(steps or [])
        self.display = bool(self.steps)
        self.refresh()

    def hide(self) -> None:
        self.display = False

    @property
    def plain(self) -> str:
        return strip_text(self.steps, max(20, self.size.width - 4))

    def render(self):
        colours = palette(self.app)
        text = Text(no_wrap=True, overflow='crop')
        plain = self.plain
        text.append(plain[:4], style=colours['verna-faint'])
        body = plain[4:]
        text.append(body, style=colours['foreground'])
        done = g('done')
        for index, char in enumerate(plain):
            if char == done:
                text.stylize(colours['success'], index, index + 1)
            elif char == g('pending'):
                text.stylize(colours['verna-faint'], index, index + 1)
            elif char == g('spinner')[0]:
                text.stylize(colours['primary'], index, index + 1)
        return text


class Ribbon(Widget):
    """Top line plus its rule: conversation title at the left; model · backend, the context meter
    and the last round's cached share (the live rate while tokens stream) at the right."""

    DEFAULT_CSS = 'Ribbon { height: 2; }'

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.title = 'New conversation'
        self.model = ''
        self.backend = ''
        self.used = None
        self.maximum = None
        self.rate = None
        self.cached = None
        self.generating = False
        self.narrow = False

    def set_title(self, title) -> None:
        self.title = str(title or 'New conversation')
        self.refresh()

    def set_model(self, model, backend) -> None:
        self.model, self.backend = str(model or ''), str(backend or '')
        self.refresh()

    def set_context(self, used=None, maximum=None, rate=None) -> None:
        if used is not None:
            self.used = used
        if maximum is not None:
            self.maximum = maximum
        if rate is not None:
            self.rate = rate
        self.refresh()

    def set_cached(self, pct) -> None:
        self.cached = pct
        self.refresh()

    def set_generating(self, generating: bool) -> None:
        self.generating = generating
        self.refresh()

    def set_narrow(self, narrow: bool) -> None:
        self.narrow = narrow
        self.refresh()

    def _parts(self) -> list:
        return _ribbon_parts(self.model, self.backend, self.used, self.maximum, cached=self.cached,
                             rate=self.rate, generating=self.generating, narrow=self.narrow)

    @property
    def plain(self) -> str:
        right = '   '.join(text for text, _role in self._parts())
        return self.title + ('   ' + right if right else '')

    def render(self):
        colours = palette(self.app)
        left = Text(self.title, style=f"bold {colours['foreground']}", no_wrap=True, overflow='ellipsis')
        right = Text(no_wrap=True)
        for n, (text, role) in enumerate(self._parts()):
            if n:
                right.append('   ')
            if role == 'meter':
                gauge, _space, pct = text.rpartition(' ')
                on = meter(self.used, self.maximum)[0]
                right.append(gauge[:on], style=colours['primary'])
                right.append(gauge[on:], style=colours['verna-faint'])
                right.append(' ' + pct, style=colours['verna-muted'])
            else:
                right.append(text, style=colours['verna-muted'])
        grid = Table.grid(expand=True)
        grid.add_column(ratio=1, no_wrap=True)
        grid.add_column(justify='right', no_wrap=True)
        grid.add_row(left, right)
        rule = Text(g('h') * max(1, self.size.width), style=colours['verna-faint'], no_wrap=True, overflow='crop')
        return Group(grid, rule)


class HintLine(Widget):
    """Bottom line: the mode word (its colour, bold) and a short note at the left, the keys that
    do something right now at the right."""

    DEFAULT_CSS = 'HintLine { height: 1; }'

    def __init__(self, screen: str = 'chat', **kwargs):
        super().__init__(**kwargs)
        self.screen_kind = screen
        self.mode = 'chat'
        self.state = 'idle'
        self.keys = ()

    def show(self, mode: str, state: str, keys=()) -> None:
        self.mode, self.state, self.keys = mode, state, tuple(keys)
        self.refresh()

    def _parts(self) -> tuple:
        return hint_parts(self.mode, self.state, self.screen_kind, self.keys)

    @property
    def plain(self) -> str:
        word, note, keys = self._parts()
        return word + (f'  {note}' if note else '') + (f'   {keys}' if keys else '')

    def render(self):
        colours = palette(self.app)
        word, note, keys = self._parts()
        colour = colours['warning'] if self.state == 'waiting' else colours.get('mode-' + self.mode, colours['primary'])
        left = Text(no_wrap=True, overflow='ellipsis')
        left.append(word, style=f'bold {colour}')
        if note:
            left.append('  ' + note, style=colours['verna-faint'])
        right = Text(keys, style=colours['verna-muted'], no_wrap=True)
        grid = Table.grid(expand=True)
        grid.add_column(ratio=1, no_wrap=True)
        grid.add_column(justify='right', no_wrap=True)
        grid.add_row(left, right)
        return grid
