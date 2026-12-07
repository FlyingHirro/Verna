"""Requests answered inside the conversation: ``ApprovalCard`` (y / a / n), ``MenuCard`` (Verna
asks a question) and ``PlanCard`` (a plan-mode turn's go / keep planning).

A card is a bordered block in the transcript. While it waits, its keys work from the empty
prompt (``VernaApp.empty_prompt_key``) or with the card focused (Tab). Once answered it collapses
to one faint line that records the decision. ``answer`` calls ``on_answer`` exactly once.
"""
from rich import box
from rich.console import Group
from rich.panel import Panel
from rich.text import Text
from textual.widget import Widget

from App.cli import approvals
from App.tui.glyphs import g
from App.tui.widgets import palette

PREVIEW_MAX_LINES = 18
CUSTOM_LABEL = 'type your own answer…'
_STYLE_KINDS = {'ansigreen': 'add', 'ansired': 'remove'}


def _tool(data: dict):
    name = data.get('nome') or data.get('name') or 'tool'
    args = data.get('args') if isinstance(data.get('args'), dict) else {}
    return name, args


def preview_kind(data: dict) -> str:
    """Which preview ``approvals._preview`` draws for this request: diff, text, command or code
    (same order of checks)."""
    name, args = _tool(data)
    if args.get('edits'):
        return 'diff'
    if args.get('content') is not None:
        return 'text'
    if name == 'run_command' or args.get('command'):
        return 'command'
    if name == 'execute_code' or args.get('code'):
        return 'code'
    return 'text'


def preview(data: dict) -> list:
    """(kind, line) pairs: 'add' / 'remove' for diff lines, else the preview's kind."""
    name, args = _tool(data)
    kind = preview_kind(data)
    return [(_STYLE_KINDS.get(style) or kind, line) for style, line in approvals._preview(name, args)]


def grant_scope_of(data: dict) -> str:
    """What 'always' would approve for this request ('' when unknown)."""
    from tools.permissions import grant_scope
    name, args = _tool(data)
    try:
        return grant_scope(name, args) or ''
    except Exception:  # A hint must never break an approval.
        return ''


def confirm_hints(data: dict) -> tuple:
    """The approval's key hints as (key, label) pairs, with [a] naming exactly what 'always'
    would approve."""
    scope = grant_scope_of(data)
    return (('y', 'once'), ('a', f'always for {scope}' if scope else 'always this conversation'), ('n', 'no'))


class Card(Widget):
    """A request waiting in the transcript. Subclasses set ``keys`` (key -> answer), ``title``
    and draw ``body_lines``; ``resolved_text`` is the line left once answered."""

    can_focus = True
    default = None
    title = ''
    DEFAULT_CSS = 'Card { height: auto; }'

    def __init__(self, data=None, on_answer=None, **kwargs):
        super().__init__(classes='card', **kwargs)
        self.data = data if isinstance(data, dict) else {}
        self.on_answer = on_answer
        self.answered = None
        self.done = False
        self.resolved = ''
        self.expired = False
        self.keys = {}

    @property
    def request_id(self):
        return self.data.get('id')

    # --- answering -----------------------------------------------------------

    def answer(self, value) -> None:
        if self.done:
            return
        self.done = True
        self.answered = value
        self.resolved = 'expired' if self.expired else self.resolved_text(value)
        self.add_class('-answered')
        self.refresh(layout=True)
        if self.on_answer is not None:
            self.on_answer(value)

    def answer_default(self) -> None:
        self.answer(self.default)

    def expire(self) -> None:
        if self.done:
            return
        self.expired = True
        self.answer(self.default)

    def answer_key(self, key: str) -> bool:
        """Answer for ``key`` when it is one of this card's keys; False lets the key through.
        Not ``handle_key``: Textual awaits ``Widget.handle_key(event)`` for every key on a
        focused widget, and a synchronous override crashed the app (bool can't be awaited)."""
        if self.done or key not in self.keys:
            return False
        self.answer(self.keys[key])
        return True

    def on_key(self, event) -> None:
        if event.key == 'escape' or self.answer_key(event.key):
            if event.key == 'escape':
                self.answer_default()
            event.stop()
            event.prevent_default()

    def hint_keys(self) -> list:
        return []

    def resolved_text(self, value) -> str:
        return str(value)

    # --- drawing -------------------------------------------------------------

    def body_lines(self, colours) -> list:
        return []

    def keys_line(self, colours) -> Text:
        line = Text(no_wrap=True, overflow='ellipsis')
        for n, (key, label) in enumerate(self.hint_keys()):
            if n:
                line.append('   ')
            line.append(key, style=f"bold {colours['foreground']} on {colours['verna-highlight']}")
            line.append(' ' + label, style=colours['verna-muted'])
        return line

    @property
    def plain(self) -> str:
        if self.done:
            return self.resolved
        colours = palette(self.app)
        lines = [line.plain for line in self.body_lines(colours)]
        lines.append(self.keys_line(colours).plain)
        return '\n'.join(lines)

    def render(self):
        colours = palette(self.app)
        if self.done:
            return Text(self.resolved, style=colours['verna-faint'], no_wrap=True, overflow='ellipsis')
        parts = list(self.body_lines(colours))
        parts.append(Text(''))
        parts.append(self.keys_line(colours))
        frame = box.ROUNDED if g('tl') == '╭' else box.ASCII
        return Panel(Group(*parts), title=Text(self.title, style=colours['warning']), title_align='left',
                     box=frame, border_style=colours['warning'], padding=(0, 1))


class ApprovalCard(Card):
    """Verna wants to run something: y once, a always (its grant scope), n no; Esc = no."""

    default = 'no'
    title = 'needs you'

    def __init__(self, data=None, on_answer=None, **kwargs):
        super().__init__(data, on_answer, **kwargs)
        self.keys = {'y': 'yes', 'a': 'conversation', 'n': 'no'}
        self.scope = grant_scope_of(self.data)

    @property
    def header(self) -> str:
        return approvals.confirm_header(self.data)

    def hint_keys(self) -> list:
        return list(confirm_hints(self.data))

    @property
    def what(self) -> str:
        """What was asked, short: a command's own line, else the header without its lead-in."""
        rows = preview(self.data)
        if rows and preview_kind(self.data) == 'command':
            return rows[0][1]
        return self.header.split(': ', 1)[-1]

    def resolved_text(self, value) -> str:
        if value == 'yes':
            return f"{g('ok')} allowed once: {self.what}"
        if value == 'conversation':
            return f"{g('ok')} allowed for this conversation: {self.scope or self.what}"
        return f"{g('fail')} denied: {self.what}"

    def body_lines(self, colours) -> list:
        lines = [Text(self.header, style=f"bold {colours['foreground']}", no_wrap=True, overflow='ellipsis')]
        rows = preview(self.data)
        tones = {'add': colours['diff-add'], 'remove': colours['diff-del']}
        for kind, line in rows[:PREVIEW_MAX_LINES]:
            lines.append(Text(line, style=tones.get(kind, colours['verna-muted']), no_wrap=True, overflow='ellipsis'))
        if len(rows) > PREVIEW_MAX_LINES:
            lines.append(Text(f'… {len(rows) - PREVIEW_MAX_LINES} more lines', style=colours['verna-faint']))
        return lines


class MenuCard(Card):
    """Verna asks a question: 1–9 or ↑↓ + Enter choose; the last row (when allowed) takes a typed
    answer from the prompt; Esc cancels (None)."""

    default = None

    def __init__(self, data=None, on_answer=None, on_custom=None, **kwargs):
        super().__init__(data, on_answer, **kwargs)
        self.options = []
        for option in self.data.get('options') or []:
            self.options.append(str(option.get('label', option.get('value', option)))
                                if isinstance(option, dict) else str(option))
        self.allow_custom = bool(self.data.get('allow_custom'))
        self.on_custom = on_custom
        self.highlighted = 0
        self.keys = {str(n + 1): label for n, label in enumerate(self.options[:9])}

    @property
    def question(self) -> str:
        return str(self.data.get('question') or self.data.get('title') or self.data.get('prompt') or 'Choose one')

    @property
    def title(self) -> str:
        return self.question

    @property
    def empty(self) -> bool:
        return not self.options and not self.allow_custom

    def rows(self) -> list:
        return self.options + ([CUSTOM_LABEL] if self.allow_custom else [])

    def answer_key(self, key: str) -> bool:
        if self.done:
            return False
        rows = self.rows()
        if key in ('up', 'down') and rows:
            self.highlighted = (self.highlighted + (1 if key == 'down' else -1)) % len(rows)
            self.refresh()
            return True
        if key == 'enter' and rows:
            if self.allow_custom and self.highlighted == len(rows) - 1:
                if self.on_custom is not None:
                    self.on_custom(self)
                return True
            self.answer(self.options[self.highlighted])
            return True
        return super().answer_key(key)

    def hint_keys(self) -> list:
        count = min(len(self.options), 9)
        keys = [(f'1–{count}' if count > 1 else '1', 'choose')] if count else []
        return keys + [('↑↓ enter', 'pick'), ('esc', 'cancel')]

    def resolved_text(self, value) -> str:
        return '→ cancelled' if value is None else f'→ chose: {value}'

    def body_lines(self, colours) -> list:
        lines = []
        for n, label in enumerate(self.rows()):
            selected = n == self.highlighted
            number = str(n + 1) if n < len(self.options) and n < 9 else ' '
            row = Text(no_wrap=True, overflow='ellipsis')
            row.append((g('you') if selected else ' ') + ' ', style=colours['primary'])
            row.append(number + '  ', style=colours['verna-faint'])
            row.append(label, style=f"bold {colours['foreground']}" if selected else colours['foreground'])
            lines.append(row)
        return lines


class PlanCard(Card):
    """The end of a plan-mode turn: y switches to auto and goes ahead, n keeps planning (Esc too).
    Lists the turn's update_plan steps when it had any."""

    default = 'keep'
    title = 'proposed plan'
    GO_TEXT = 'Go ahead with the plan.'

    def __init__(self, steps=(), on_answer=None, **kwargs):
        super().__init__(None, on_answer, **kwargs)
        self.steps = [(str(step), status) for step, status in steps or []]
        self.keys = {'y': 'go', 'n': 'keep'}

    def hint_keys(self) -> list:
        return [('y', 'go, in auto'), ('n', 'keep planning')]

    def resolved_text(self, value) -> str:
        return '→ going ahead in auto' if value == 'go' else '→ kept planning'

    def body_lines(self, colours) -> list:
        lines = []
        for n, (step, _status) in enumerate(self.steps, 1):
            row = Text(no_wrap=True, overflow='ellipsis')
            row.append(f'{n}  ', style=colours['verna-faint'])
            row.append(step, style=colours['foreground'])
            lines.append(row)
        return lines
