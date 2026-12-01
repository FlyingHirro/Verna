"""The key list (``HelpModal``, F1) and ``hint_text`` for dialog key hints. Approvals and menus
are answered inline (``App.tui.cards``)."""
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Static

from App.tui.widgets import palette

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


def hint_text(hints, colours) -> Text:
    text = Text()
    for key, label in hints:
        text.append(key, style=f"bold {colours['primary']}")
        text.append(label, style=colours['verna-muted'])
    return text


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
