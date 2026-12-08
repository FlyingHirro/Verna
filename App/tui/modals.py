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
    ('Esc', 'close glance / answer the waiting card / interrupt the turn (twice: stop waiting)'),
    ('Ctrl+C', 'interrupt while busy; twice on an empty box: quit'),
    ('Ctrl+D', 'quit'),
    ('Tab', 'complete in the finder; on an empty box, cycle mode; while typing, go to a waiting card'),
    ('/  @  #', 'finder: commands, files, conversations'),
    ('Ctrl+P / Ctrl+L', 'finder on commands (/) / on conversations (#)'),
    ('Ctrl+G / Ctrl+B', 'glance: session details, changes, running commands'),
    ('y / a / n, 1–9', 'answer the card waiting on you'),
    ('1–3', 'home: resume a recent conversation'),
    ('Ctrl+T', 'show / hide thinking'),
    ('Ctrl+O', "expand the running step's output, or open / fold the newest tool tree"),
    ('Ctrl+K', 'model'),
    ('Ctrl+R', 'continue the answer after it was stopped or cut short'),
    ('PageUp / PageDown', 'scroll the conversation'),
    ('Ctrl+Home / Ctrl+End', 'top / bottom of the conversation'),
    ('F1', 'this list'),
)


def sheet_header(title: str, hints, colours, width: int) -> Text:
    """A sheet's first row, ``width`` columns: the title at the left, the keys at the right,
    a rule between them."""
    from App.tui.glyphs import g
    keys = '   '.join(f'{key}{label.rstrip()}' for key, label in hints)
    room = max(1, width - len(keys) - 2)
    title = title if len(title) <= room - 2 else title[:max(1, room - 3)] + '…'
    fill = max(1, width - len(title) - len(keys) - 2)
    line = Text(no_wrap=True, overflow='crop')
    line.append(title, style=f"bold {colours['foreground']}")
    line.append(' ' + g('h') * fill + ' ', style=colours.get('verna-faint', colours['foreground']))
    line.append(keys, style=colours.get('verna-muted', colours['foreground']))
    return line


def header_width(app) -> int:
    """Columns inside a sheet (it spans the screen, less its side padding)."""
    return max(20, app.size.width - 4)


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
            yield Static(sheet_header('Keys', (('esc', ' close'),), colours, header_width(self.app)),
                         classes='modal-title')
            yield Static(body, id='help-keys')
            yield Static(hint_text((('esc', ' close'),), colours), classes='modal-hints')

    def action_close(self) -> None:
        self.dismiss()
