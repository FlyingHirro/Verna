"""Dialogs over the chat: approvals (``ConfirmModal``), menus (``MenuModal``) and the key list
(``HelpModal``). Each is a centred card over a dimmed backdrop.

The approval text comes from ``approvals.confirm_header`` for the title and
``approvals._preview`` for the preview, shown here with the theme's colours.
"""
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option

from App.cli import approvals
from App.tui.widgets import palette

CONFIRM_HINTS = (('[y]', ' yes  '), ('[a]', ' always this conversation  '), ('[n]', ' no  '), ('esc', ' = no'))
MENU_HINTS = (('↑↓', ' choose  '), ('enter', ' select  '), ('esc', ' = cancel'))
CUSTOM_LABEL = 'Type your own answer…'
KEYS = (
    ('Enter', 'send the message'),
    ('Shift+Enter / Ctrl+J / Alt+Enter', 'new line'),
    ('Esc', 'interrupt the running turn (twice: stop waiting)'),
    ('Ctrl+C', 'interrupt while busy; twice on an empty box: quit'),
    ('Ctrl+D', 'quit'),
    ('Tab', 'complete the highlighted command; on an empty box, cycle mode'),
    ('Ctrl+P', 'command palette'),
    ('Ctrl+B', 'side panel'),
    ('Ctrl+T', 'show / hide thinking'),
    ('Ctrl+O', 'expand the last tool output'),
    ('Ctrl+L', 'sessions'),
    ('Ctrl+K', 'model'),
    ('PageUp / PageDown', 'scroll the conversation'),
    ('Ctrl+Home / Ctrl+End', 'top / bottom of the conversation'),
    ('F1', 'this list'),
)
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


def confirm_hints(data: dict) -> tuple:
    """The approval's key hints, with [a] naming exactly what 'always' would approve."""
    from tools.permissions import grant_scope
    name, args = _tool(data)
    try:
        scope = grant_scope(name, args)
    except Exception:  # A hint must never break an approval.
        scope = ''
    always = f' always: {scope}  ' if scope else CONFIRM_HINTS[1][1]
    return (CONFIRM_HINTS[0], ('[a]', always), *CONFIRM_HINTS[2:])


def hint_text(hints, colours) -> Text:
    text = Text()
    for key, label in hints:
        text.append(key, style=f"bold {colours['primary']}")
        text.append(label, style=colours['verna-muted'])
    return text


class RequestModal(ModalScreen):
    """An approval or menu for the host request ``data`` (its ``id`` lets it expire)."""

    default = None

    def __init__(self, data: dict, **kwargs):
        super().__init__(**kwargs)
        self.data = data if isinstance(data, dict) else {}

    @property
    def request_id(self):
        return self.data.get('id')

    def answer_default(self) -> None:
        """Esc, Ctrl+C, an expired request or the end of the turn: deny / cancel."""
        if not self.is_attached or self not in self.app.screen_stack:
            return
        app = self.app
        while app.screen is not self and isinstance(app.screen, ModalScreen):
            app.screen.dismiss(None)  # A picker above it gets None, never a dropped callback.
        if app.screen is self:
            self.dismiss(self.default)


class ConfirmModal(RequestModal):
    """Returns 'yes' | 'conversation' | 'no' (keys y / a / n; Esc = no)."""

    default = 'no'
    BINDINGS = [
        Binding('y', "choose('yes')", 'yes', show=False),
        Binding('a', "choose('conversation')", 'always', show=False),
        Binding('n', "choose('no')", 'no', show=False),
        Binding('escape', "choose('no')", 'no', priority=True, show=False),
    ]

    @property
    def header(self) -> str:
        return approvals.confirm_header(self.data)

    @property
    def hints(self) -> str:
        return ''.join(key + label for key, label in confirm_hints(self.data))

    @property
    def preview_text(self) -> str:
        return '\n'.join(line for _kind, line in preview(self.data))

    def compose(self) -> ComposeResult:
        colours = palette(self.app)
        lines = preview(self.data)
        with Vertical(id='confirm-card', classes='modal-card'):
            yield Static(Text(self.header, style=f"bold {colours['foreground']}"), id='confirm-title',
                         classes='modal-title')
            if lines:
                body = Text()
                tones = {'add': colours['success'], 'remove': colours['error']}
                for n, (kind, line) in enumerate(lines):
                    body.append(line + ('\n' if n < len(lines) - 1 else ''), style=tones.get(kind, colours['foreground']))
                with VerticalScroll(id='confirm-scroll', classes='modal-scroll'):
                    yield Static(body, id='confirm-preview', classes='modal-preview -' + preview_kind(self.data))
            yield Static(hint_text(confirm_hints(self.data), colours), id='confirm-hints', classes='modal-hints')

    def action_choose(self, answer: str) -> None:
        self.dismiss(answer)


class MenuModal(RequestModal):
    """Returns the chosen option, the typed answer (``allow_custom``) or None (Esc)."""

    default = None
    BINDINGS = [Binding('escape', 'cancel', 'cancel', priority=True, show=False)]

    def __init__(self, data: dict, **kwargs):
        super().__init__(data, **kwargs)
        self.options = []
        for option in self.data.get('options') or []:
            self.options.append(str(option.get('label', option.get('value', option)))
                                if isinstance(option, dict) else str(option))
        self.allow_custom = bool(self.data.get('allow_custom'))

    @property
    def question(self) -> str:
        return str(self.data.get('question') or self.data.get('title') or self.data.get('prompt') or 'Choose one')

    def compose(self) -> ComposeResult:
        colours = palette(self.app)
        items = [Option(label, id=f'o{n}') for n, label in enumerate(self.options)]
        if self.allow_custom:
            items.append(Option(CUSTOM_LABEL, id='custom'))
        with Vertical(id='menu-card', classes='modal-card'):
            yield Static(Text(self.question, style=f"bold {colours['foreground']}"), classes='modal-title')
            yield OptionList(*items, id='menu-options')
            custom = Input(placeholder='Your answer', id='menu-custom')
            custom.display = False
            yield custom
            yield Static(hint_text(MENU_HINTS, colours), classes='modal-hints')

    def on_mount(self) -> None:
        if not self.options and not self.allow_custom:
            self.dismiss(None)
            return
        options = self.query_one('#menu-options', OptionList)
        options.highlighted = 0
        options.focus()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        if event.option.id == 'custom':
            custom = self.query_one('#menu-custom', Input)
            custom.display = True
            custom.focus()
            return
        self.dismiss(self.options[event.option_index])

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self.dismiss(event.value.strip() or None)

    def action_cancel(self) -> None:
        self.dismiss(None)


class HelpModal(ModalScreen):
    """Every key binding (F1)."""

    BINDINGS = [
        Binding('escape', 'close', 'close', priority=True, show=False),
        Binding('q', 'close', 'close', show=False),
    ]

    @property
    def text(self) -> str:
        return '\n'.join(f'{keys}  {what}' for keys, what in KEYS)

    def compose(self) -> ComposeResult:
        colours = palette(self.app)
        width = max(len(keys) for keys, _what in KEYS) + 3
        body = Text()
        for n, (keys, what) in enumerate(KEYS):
            body.append(keys.ljust(width), style=f"bold {colours['primary']}")
            body.append(what + ('\n' if n < len(KEYS) - 1 else ''), style=colours['foreground'])
        with Vertical(id='help-card', classes='modal-card'):
            yield Static(Text('Keys', style=f"bold {colours['foreground']}"), classes='modal-title')
            yield Static(body, id='help-keys')
            yield Static(hint_text((('esc', ' close'),), colours), classes='modal-hints')

    def action_close(self) -> None:
        self.dismiss()
