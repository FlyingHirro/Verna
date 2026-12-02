"""The finder: one sheet above the prompt for everything searchable.

``/`` searches commands first, then files and conversations; ``@word`` searches the folder's
files; ``#`` searches this folder's conversations (ctrl+p types ``/``, ctrl+l types ``#``). The
prompt line is the search box. Up/Down move the highlight, Tab completes into the prompt, Enter
completes a command (and sends one already complete), attaches a file or opens a conversation;
Esc closes the sheet and keeps the text.

Commands keep the old autofill's rules: a prefix match wins over a substring match, and the sheet
steps aside once the typed token is a whole command.
"""
from typing import NamedTuple

from rich.style import Style
from rich.text import Text
from textual.widget import Widget

from App.cli.render import _one_line
from App.tui import pickers
from App.tui.widgets import command_entries, palette

GROUP_ORDER = ('commands', 'files', 'conversations')
OWN_LIMIT = 8      # Rows of a group in its own scope (@ or #).
MIXED_LIMIT = 3    # Rows of files / conversations under a '/' search.
SCANNING = 'scanning…'
LOADING = 'loading…'


class FinderItem(NamedTuple):
    """One row. ``name`` comes first so command rows read like the old (name, args, what)."""
    name: str
    args: str = ''
    what: str = ''
    kind: str = 'command'     # 'command' | 'file' | 'conversation' | 'note'
    value: str = ''
    shortcut: str = ''
    current: str = ''


def trigger(text: str, cursor) -> tuple | None:
    """(scope, query) for what is being typed, or None for plain text / a finished command."""
    text = str(text or '')
    line = text.lstrip()
    if line.startswith('/'):
        token = line[1:]
        if ' ' in token or '\n' in token:
            return None
        return 'all', token
    if line.startswith('#') and '\n' not in line:
        return 'conversations', line[1:]
    row, column = cursor if cursor is not None else (0, len(text))
    lines = text.split('\n')
    current = lines[row][:column] if row < len(lines) else ''
    word = current.rsplit(' ', 1)[-1]
    if word.startswith('@') and ' ' not in word and (len(current) == len(word) or current[-len(word) - 1] == ' '):
        return 'files', word[1:]
    return None


def _command_items(commands) -> list:
    items = []
    for entry in commands:
        if isinstance(entry, FinderItem):
            items.append(entry)
        else:
            name, args, what = entry
            items.append(FinderItem(name, args, what, 'command', '/' + name))
    return items


def match_commands(token: str, items) -> list:
    """Commands starting with ``token``; when none do, those containing it (name or description)."""
    token = token.lower()
    prefix = [i for i in items if i.name.startswith(token)]
    return prefix or [i for i in items if token in i.name or token in i.what.lower()]


def _ranked(query: str, rows, key, limit: int) -> list:
    if not query:
        return list(rows)[:limit]
    scored = [(pickers.match_score(query, key(row)), n, row) for n, row in enumerate(rows)]
    scored = [item for item in scored if item[0] > 0]
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [row for _score, _n, row in scored[:limit]]


def _conversation_items(conversations) -> list:
    items = []
    for conv in conversations or []:
        if not isinstance(conv, dict) or conv.get('id') is None:
            continue
        title = str(conv.get('titulo') or conv.get('title') or 'Untitled')
        when = pickers._when(conv.get('atualizado_em') or conv.get('updated_at'))
        items.append(FinderItem(title, '', when, 'conversation', str(conv['id'])))
    return items


def results(scope: str, query: str, commands, files, conversations, changed=frozenset()) -> list:
    """[(group, [FinderItem])] in the order commands, files, conversations; empty groups left out."""
    groups = []
    if scope == 'all':
        groups.append(('commands', match_commands(query, _command_items(commands))))
    if scope == 'files' or (scope == 'all' and query):
        limit = OWN_LIMIT if scope == 'files' else MIXED_LIMIT
        rows = _ranked(query, files or [], lambda path: path, limit)
        groups.append(('files', [FinderItem(path, '', 'changed today' if path in changed else '', 'file', path)
                                 for path in rows]))
    if scope == 'conversations' or (scope == 'all' and query):
        limit = OWN_LIMIT if scope == 'conversations' else MIXED_LIMIT
        groups.append(('conversations', _ranked(query, _conversation_items(conversations), lambda i: i.name, limit)))
    return [(name, items) for name, items in groups if items]


class FinderSheet(Widget):
    """The sheet itself. ``show_for(text, cursor)`` follows the prompt; the app's ``finder_source``
    supplies files and conversations (loaded once, off the UI thread)."""

    DEFAULT_CSS = 'FinderSheet { height: auto; }'
    MAX_LINES = 8
    RESERVE = 1          # Rows kept for the '… N more' line when the list is longer.

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.entries = command_entries()
        self.scope = None
        self.token = ''
        self.span = None         # (row, start, end) of an '@word' query in the prompt.
        self.groups = []
        self.candidates = []     # Selectable rows, in display order.
        self.scanning = False    # The scope's rows are still loading (a note row says so).
        self.waiting = False     # Rows were loading at the last match: match again when they land.
        self.selected = 0
        self.display = False
        self._last = ('', None)

    # --- matching --------------------------------------------------------------

    @property
    def visible(self) -> bool:
        return bool(self.display and (self.candidates or self.scanning))

    def _commands(self) -> list:
        from App.tui.palette import COMMAND_KEYS, TUI_COMMAND_KEYS
        app = self.app
        model = ' · '.join(p for p in (getattr(app, 'model_name', ''), getattr(app, 'backend_name', '')) if p)
        items = []
        for name, args, what in self.entries:
            current = model if name == 'model' else ''
            items.append(FinderItem(name, args, what, 'command', '/' + name,
                                    TUI_COMMAND_KEYS.get(name) or COMMAND_KEYS.get(name, ''), current))
        return items

    def show_for(self, text: str, cursor=None) -> None:
        self._last = (text, cursor)
        self.span = None
        found = trigger(text, cursor)
        if found is None:
            self.hide()
            return
        scope, query = found
        self.scope = scope
        self.token = query.lower() if scope == 'all' else query
        if scope == 'all' and any(entry[0] == self.token for entry in self.entries):
            self.hide()  # A whole command: nothing left to complete.
            return
        if scope == 'files':
            row, column = cursor if cursor is not None else (0, len(text))
            self.span = (row, column - len(query), column)
        source = getattr(self.app, 'finder_source', None)
        files, scanning = source('files') if source and (scope == 'files' or (scope == 'all' and query)) else ([], False)
        convs, loading = source('conversations') if source and scope in ('conversations', 'all') else ([], False)
        changed = getattr(self.app, 'changed_paths', lambda: frozenset())()
        self.groups = results(scope, query, self._commands(), files, convs, changed)
        self.waiting = scanning or loading
        self.scanning = (scanning and scope == 'files') or (loading and scope == 'conversations')
        self.candidates = [item for _name, items in self.groups for item in items]
        if not self.candidates and not self.scanning:
            self.hide()
            return
        self.selected = min(self.selected, max(0, len(self.candidates) - 1))
        self.display = True
        self.refresh(layout=True)

    def refresh_results(self) -> None:
        """Data arrived (files scanned, conversations listed): match again, unless closed with Esc."""
        if self.display or self.waiting:
            self.show_for(*self._last)

    def dismiss(self) -> None:
        """Esc: close and stay closed until the text changes."""
        self.waiting = False
        self.hide()

    def hide(self) -> None:
        self.span = None
        self.candidates = []
        self.groups = []
        self.scanning = False
        self.selected = 0
        self.display = False

    def move(self, delta: int) -> None:
        """Move the highlight, wrapping around the list."""
        if self.candidates:
            self.selected = (self.selected + delta) % len(self.candidates)
            self.refresh()

    def chosen(self):
        return self.candidates[self.selected] if self.candidates else None

    def pending(self) -> bool:
        """True when Enter / Tab has something to do: a longer command, a file, a conversation."""
        item = self.chosen()
        if item is None:
            return False
        return item.kind != 'command' or item.name != self.token

    def accept(self, text: str) -> str:
        """``text`` with the typed command token replaced by the highlighted command (args get a
        space); for a conversation, '/resume <id>'."""
        item = self.chosen()
        if item is None:
            return str(text or '')
        if item.kind == 'conversation':
            return f'/resume {item.value}'
        if item.kind != 'command':
            return str(text or '')
        line, *rest = str(text or '').split('\n')
        lead = len(line) - len(line.lstrip())
        return '\n'.join(['/' + item.name + (' ' if item.args else '') + line[lead + 1 + len(self.token):], *rest])

    # --- layout ----------------------------------------------------------------

    def _display(self) -> list:
        """('label', group) / ('item', index) / ('note', text) rows; labels only with 2+ groups."""
        rows = []
        index = 0
        labelled = len(self.groups) > 1
        for name, items in self.groups:
            if labelled:
                rows.append(('label', name))
            for _item in items:
                rows.append(('item', index))
                index += 1
        if self.scanning:
            rows.append(('note', SCANNING if self.scope == 'files' else LOADING))
        return rows

    def get_content_height(self, container, viewport, width: int) -> int:
        """The rows it wants (up to MAX_LINES, plus the '… N more' line); CSS max-height caps it,
        and ``rows`` then fits what it got. Measured from the matches, never from the current
        height, so a sheet that showed one row can grow again."""
        total = len(self._display())
        if total <= self.MAX_LINES + self.RESERVE:
            return total
        return self.MAX_LINES + self.RESERVE

    def room(self) -> int:
        """Rows inside the panel (border and padding excluded), or the size it will be measured to."""
        room = self.content_region.height
        return room if room > 0 else self.MAX_LINES + self.RESERVE

    def rows(self) -> int:
        """Rows shown at once: what fits, less ``RESERVE`` when there are more than that."""
        room = self.room()
        total = len(self._display())
        if total <= room:
            return total
        return max(1, min(self.MAX_LINES, room - self.RESERVE))

    def window(self) -> tuple:
        """The shown slice of display rows, sliding one row at a time so the highlight stays on screen."""
        display = self._display()
        total = len(display)
        rows = self.rows()
        if total <= rows:
            return 0, total
        at = next((n for n, row in enumerate(display) if row == ('item', self.selected)), 0)
        start = max(0, min(at - rows + 1, total - rows))
        return start, start + rows

    def _label(self, item) -> str:
        if item.kind == 'file':
            return '@ ' + item.name
        if item.kind == 'conversation':
            return '# ' + item.name
        return '/' + item.name + ((' ' + item.args) if item.args else '')

    def content(self, colours):
        display = self._display()
        start, stop = self.window()
        shown = display[start:stop]
        if not shown:  # Textual renders hidden widgets too; an empty box draws nothing.
            return Text()
        items = [self.candidates[i] for kind, i in shown if kind == 'item']
        width = max([len(self._label(item)) for item in items] or [0]) + 2
        row_width = self.content_region.width or width + 12
        bar = Style(color=colours['background'], bgcolor=colours['secondary'], bold=True)
        block = Text(no_wrap=True, overflow='ellipsis')
        for n, (kind, value) in enumerate(shown):
            if n:
                block.append('\n')
            if kind == 'label':
                block.append(value, style=colours['verna-faint'])
                continue
            if kind == 'note':
                block.append('  ' + value, style=f"italic {colours['verna-faint']}")
                continue
            item = self.candidates[value]
            right = '   '.join(p for p in (item.current, item.shortcut) if p)
            room = row_width - 2 - width - (len(right) + 2 if right else 0)
            description = _one_line(item.what, room) if room > 0 else ''
            label = self._label(item).ljust(width)
            if value == self.selected:
                line = ('> ' + label + description).ljust(row_width - (len(right) + 2 if right else 0))
                line = (line + ('  ' + right if right else '')).ljust(row_width)[:row_width]
                block.append(line, style=bar)
                continue
            block.append('  ', style=colours['verna-muted'])
            block.append(label, style=colours['secondary'] if item.kind == 'command' else colours['foreground'])
            if description:
                block.append(description, style=colours['verna-muted'])
            if right:
                pad = max(2, row_width - 2 - width - len(description) - len(right))
                block.append(' ' * pad + right, style=colours['verna-faint'])
        hidden = len(display) - len(shown)
        if hidden:
            block.append('\n  ' + f'… {hidden} more', style=f"italic {colours['verna-muted']}")
        return block

    def render(self):
        return self.content(palette(self.app))

    @property
    def plain(self) -> str:
        return self.content(palette(self.app)).plain
