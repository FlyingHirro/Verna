"""Searchable list dialogs: ``PickerModal`` (the ``pick`` of slash commands: models, effort,
permission, themes) and ``SkillsModal``. ``list_files`` and ``match_score`` also serve the finder.

Each is a card with a search box over a list; the current item is marked with ``●``. Typing
filters (substring first, then in-order letters), ↑↓ move, Enter chooses, Esc cancels (None).
"""
import os
import time

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option

from App.tui.modals import header_width, hint_text, sheet_header
from App.tui.widgets import palette

LIST_HINTS = (('↑↓', ' choose  '), ('enter', ' select  '), ('esc', ' cancel'))
SKILL_HINTS = (('↑↓', ' choose  '), ('enter', ' turn on / off  '), ('esc', ' close'))
MAX_SHOWN = 200
MAX_FILES = 20000
MAX_DIRS = 5000   # Folders visited at most (a huge tree with few files must not scan forever).
SKIP_DIRS = frozenset({'.git', 'node_modules', '.venv', '__pycache__', 'dist', 'build'})
MARK = '● '
_BOUNDARY = '/\\ _-.'


def match_score(query: str, text: str) -> int:
    """0 when ``text`` does not match ``query``; higher is better (substring beats scattered letters)."""
    q, t = query.strip().lower(), str(text).lower()
    if not q:
        return 1
    index = t.find(q)
    if index >= 0:
        return 1000 - min(index, 500) + (200 if index == 0 or t[index - 1] in _BOUNDARY else 0)
    pos = gaps = 0
    for ch in q:
        found = t.find(ch, pos)
        if found < 0:
            return 0
        gaps += found - pos
        pos = found + 1
    return max(1, 500 - gaps)


def list_files(folder: str, limit: int = MAX_FILES, *, max_dirs: int = MAX_DIRS, stop=None) -> list:
    """Files under ``folder`` as '/'-separated relative paths, dependency and build folders
    skipped; at most ``limit`` files from at most ``max_dirs`` folders. ``stop`` (an Event)
    ends the scan early."""
    found = []
    for visited, (root, dirs, files) in enumerate(os.walk(folder), 1):
        if visited > max_dirs or (stop is not None and stop.is_set()):
            break
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        rel_root = os.path.relpath(root, folder)
        for name in sorted(files):
            rel = name if rel_root in ('.', '') else os.path.join(rel_root, name)
            found.append(rel.replace('\\', '/'))
            if len(found) >= limit:
                return found
    return found


class ListModal(ModalScreen):
    """A search box over ``items`` ((value, label, detail) triples); returns the chosen value."""

    BINDINGS = [
        Binding('escape', 'cancel', 'cancel', priority=True, show=False),
        Binding('down', 'move(1)', 'down', priority=True, show=False),
        Binding('up', 'move(-1)', 'up', priority=True, show=False),
        Binding('pagedown', 'move(10)', 'page down', priority=True, show=False),
        Binding('pageup', 'move(-10)', 'page up', priority=True, show=False),
    ]
    hints = LIST_HINTS
    placeholder = 'Search'

    def __init__(self, title: str, items=(), *, current=None, **kwargs):
        super().__init__(**kwargs)
        self.heading = title
        self.items = list(items)
        self.current = current
        self.shown = []

    def compose(self) -> ComposeResult:
        colours = palette(self.app)
        with Vertical(classes='modal-card picker-card'):
            yield Static(sheet_header(self.heading, self.hints, colours, header_width(self.app)), classes='modal-title')
            yield Input(placeholder=self.placeholder, id='picker-search', compact=True)
            yield OptionList(id='picker-options')
            yield Static(hint_text(self.hints, colours), classes='modal-hints')

    def on_mount(self) -> None:
        self.refilter()
        self.query_one('#picker-search', Input).focus()

    # --- list --------------------------------------------------------------

    def is_marked(self, value) -> bool:
        return value == self.current

    def label(self, value, label, detail) -> Text:
        colours = palette(self.app)
        text = Text(no_wrap=True, overflow='ellipsis')
        if self.is_marked(value):
            text.append(MARK, style=f"bold {colours['primary']}")
            text.append(str(label), style=f"bold {colours['foreground']}")
        else:
            text.append('  ')
            text.append(str(label), style=colours['foreground'])
        if detail:
            text.append('  ' + str(detail), style=colours['verna-muted'])
        return text

    def set_items(self, items) -> None:
        self.items = list(items)
        if self.is_mounted:
            self.refilter()

    def refilter(self) -> None:
        query = self.query_one('#picker-search', Input).value
        ranked = []
        for order, (value, label, detail) in enumerate(self.items):
            score = match_score(query, f'{label} {detail or ""}') if query.strip() else 1
            if score:
                ranked.append((-score, order, value, label, detail))
        ranked.sort(key=lambda item: (item[0], item[1]))
        ranked = ranked[:MAX_SHOWN]
        self.shown = [value for _s, _o, value, _l, _d in ranked]
        options = self.query_one('#picker-options', OptionList)
        options.clear_options()
        options.add_options([Option(self.label(value, label, detail)) for _s, _o, value, label, detail in ranked])
        if self.shown:
            options.highlighted = self.shown.index(self.current) if (
                not query.strip() and self.current in self.shown) else 0

    def on_input_changed(self, event: Input.Changed) -> None:
        event.stop()
        self.refilter()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        highlighted = self.query_one('#picker-options', OptionList).highlighted
        if highlighted is not None and 0 <= highlighted < len(self.shown):
            self.pick_value(self.shown[highlighted])

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        self.pick_value(self.shown[event.option_index])

    def action_move(self, step: int) -> None:
        options = self.query_one('#picker-options', OptionList)
        if not self.shown:
            return
        index = options.highlighted if options.highlighted is not None else 0
        options.highlighted = max(0, min(len(self.shown) - 1, index + step))

    def pick_value(self, value) -> None:
        self.dismiss(value)

    def action_cancel(self) -> None:
        self.dismiss(None)


class PickerModal(ListModal):
    """``pick(title, labels) -> index | None`` for slash commands. A label starting with
    ``'* '`` is the current one (the CLI's marker); ``current`` may also be given."""

    def __init__(self, title: str, labels, *, current=None, **kwargs):
        labels = [str(label) for label in labels]
        marked = [n for n, label in enumerate(labels) if label.startswith('* ')]
        if all(label.startswith(('* ', '  ')) for label in labels) and labels:
            labels = [label[2:] for label in labels]
        if current is None and marked:
            current = marked[0]
        super().__init__(title, [(n, label, '') for n, label in enumerate(labels)], current=current, **kwargs)
        self.labels = labels

    def choose(self, index: int) -> None:
        self.dismiss(index)


def _when(ts) -> str:
    try:
        return time.strftime('%Y-%m-%d %H:%M', time.localtime(float(ts)))
    except (TypeError, ValueError, OverflowError, OSError):
        return ''


class SkillsModal(ListModal):
    """Skills with their descriptions, active ones marked; returns the skill to turn on / off."""

    hints = SKILL_HINTS
    placeholder = 'Search skills'

    def __init__(self, catalog, active=(), **kwargs):
        items = [(s['name'], s['name'], s.get('description') or '') for s in catalog or []
                 if isinstance(s, dict) and s.get('name')]
        super().__init__('Skills', items, **kwargs)
        self.active = set(active)

    def is_marked(self, value) -> bool:
        return value in self.active

    @property
    def text(self) -> str:
        return '\n'.join(f'{name}  {detail}' for name, _label, detail in self.items)
