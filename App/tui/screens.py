"""Screens of the full-screen app. ``HomeScreen``: a greeting, the prompt, recent conversations
(1–3 resume one) and the footer."""
import subprocess

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import Static

from App.tui.bars import HintLine
from App.tui.finder import FinderSheet
from App.tui.glyphs import g
from App.tui.greetings import pick_greeting
from App.tui.pickers import _when
from App.tui.widgets import PromptInput, palette

PLACEHOLDER = 'What are we doing?'
RECENT = 3  # Conversations listed on the home screen (keys 1–3).
MODE_LABELS = {'chat': 'Chat', 'auto': 'Auto', 'plan': 'Plan'}

def git_branch(folder: str) -> str:
    """The checked-out branch of ``folder`` (short commit when detached), or '' outside a repo."""
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

    def git(*args):
        proc = subprocess.run(['git', '-C', folder, *args], capture_output=True, timeout=3,
                              creationflags=flags, stdin=subprocess.DEVNULL)
        return proc.stdout.decode('utf-8', 'replace').strip() if proc.returncode == 0 else ''

    try:
        branch = git('rev-parse', '--abbrev-ref', 'HEAD')
        return git('rev-parse', '--short', 'HEAD') if branch == 'HEAD' else branch
    except (OSError, subprocess.SubprocessError, ValueError):
        return ''


def git_clean(folder: str):
    """True when ``folder``'s work tree has no changes, False when it has some, None outside a repo."""
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    try:
        proc = subprocess.run(['git', '-C', folder, 'status', '--porcelain'], capture_output=True, timeout=3,
                              creationflags=flags, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return None if proc.returncode != 0 else not proc.stdout.strip()


def recent_rows(conversations, n: int = RECENT) -> list:
    """[(id, title, 'when · N messages')] of the newest ``n`` conversations, as listed."""
    rows = []
    for conv in conversations or []:
        if not isinstance(conv, dict) or conv.get('id') is None:
            continue
        parts = [_when(conv.get('atualizado_em') or conv.get('updated_at'))]
        if conv.get('task_status') == 'interrupted':  # Last night's run died: say so, and how to resume.
            parts.insert(0, 'interrupted · send "continue"')
        count = conv.get('messages', conv.get('mensagens'))
        if isinstance(count, int):
            parts.append(f'{count} messages')
        rows.append((str(conv['id']), str(conv.get('titulo') or conv.get('title') or 'Untitled'),
                     ' · '.join(p for p in parts if p)))
        if len(rows) == n:
            break
    return rows


def show_sigil(screen) -> None:
    """Draw ``screen``'s mode sigil (› chat, » auto, ◇ plan) in the mode's colour."""
    colours = palette(screen.app)
    mode = screen.app.mode
    colour = colours.get('mode-' + mode, colours['primary'])
    sigil = Text(no_wrap=True)
    sigil.append(g(mode), style=f'bold {colour}')
    screen.query_one('#sigil', Static).update(sigil)


def top_line(width: int, left: Text, right: Text) -> Text:
    """``left`` and ``right`` on one line ``width`` columns wide (right-aligned)."""
    gap = max(1, width - len(left.plain) - len(right.plain))
    line = Text(no_wrap=True, overflow='ellipsis')
    line.append_text(left)
    line.append(' ' * gap)
    line.append_text(right)
    return line


def _version() -> str:
    from App.verna_cli import VERSION
    return VERSION


class HomeScreen(Screen):
    """Shown until a conversation starts (and after /new)."""

    def __init__(self, prompt=None, **kwargs):
        super().__init__(**kwargs)
        self._prompt = prompt  # None: the command line's prompt (`verna "..."`).
        self._branch = ''
        self._clean = None
        self.greeting = pick_greeting()
        self.recent = []

    def compose(self) -> ComposeResult:
        yield Static(id='home-top')
        with Vertical(id='home'):
            yield Static(id='greeting')
            yield FinderSheet(id='finder')
            with Vertical(id='dock'):
                with Horizontal(id='prompt-row'):
                    yield Static(id='sigil')
                    yield PromptInput((self.app.options.prompt if self._prompt is None else self._prompt) or '',
                                      id='prompt', placeholder=PLACEHOLDER, compact=True,
                                      highlight_cursor_line=False, soft_wrap=True)
            yield HintLine('home', id='hints')
            yield Static(id='recent')
            yield Static(id='night-shift')
        with Horizontal(id='footer'):
            yield Static(id='footer-left')
            yield Static(id='footer-right')

    def on_mount(self) -> None:
        self.query_one('#recent', Static).display = False
        self.restyle()
        for name in ('mode', 'model_name', 'backend_name'):
            self.watch(self.app, name, lambda _value: self.show_mode_line(), init=False)
        self.app.theme_changed_signal.subscribe(self, lambda _theme: self.restyle())
        self.query_one('#prompt', PromptInput).focus()
        self.run_worker(self._load_branch, thread=True, group='home-branch', exit_on_error=False)
        self.run_worker(self._load_recent, thread=True, group='home-recent', exit_on_error=False)
        if hasattr(self.app, 'morning_line'):
            self.run_worker(self._load_night_shift, thread=True, group='home-night-shift', exit_on_error=False)

    # --- drawing -----------------------------------------------------------

    def colours(self) -> dict:
        return palette(self.app)

    def restyle(self) -> None:
        """(Re)draw every styled line, e.g. after a theme change."""
        colours = self.colours()
        self.query_one('#greeting', Static).update(Text(self.greeting, style=f"italic {colours['foreground']}"))
        self.show_mode_line()
        self.show_recent()
        self.show_footer()

    def show_mode_line(self) -> None:
        show_sigil(self)
        self.query_one('#hints', HintLine).show(self.app.mode, 'idle')
        self.show_top()

    def show_top(self) -> None:
        colours = self.colours()
        left = Text(no_wrap=True)
        left.append(g('mark') + ' ', style=colours['primary'])
        left.append('verna', style=f"bold {colours['foreground']}")
        label = ' · '.join(p for p in (self.app.model_name, self.app.backend_name) if p)
        right = Text(label, style=colours['verna-muted'], no_wrap=True)
        self.query_one('#home-top', Static).update(top_line(max(20, self.app.size.width - 4), left, right))

    def show_recent(self) -> None:
        widget = self.query_one('#recent', Static)
        widget.display = bool(self.recent)
        if not self.recent:
            return
        colours = self.colours()
        width = min(74, max(30, self.app.size.width - 8))
        text = Text(no_wrap=True, overflow='ellipsis')
        text.append('pick up where you left off', style=colours['verna-faint'])
        for n, (_id, title, detail) in enumerate(self.recent, 1):
            row = Text(no_wrap=True, overflow='ellipsis')
            row.append(f'{n}', style=f"bold {colours['foreground']} on {colours['verna-highlight']}")
            row.append('  ' + title, style=colours['foreground'])
            text.append('\n')
            text.append_text(top_line(width, row, Text(detail, style=colours['verna-muted'])))
        text.append('\n   all conversations  ctrl+l', style=colours['verna-faint'])
        widget.update(text)

    def show_footer(self) -> None:
        colours = self.colours()
        session = self.app.session
        left = Text(no_wrap=True, overflow='ellipsis')
        left.append(str(session.folder), style=colours['verna-muted'])
        if self._branch:
            left.append('  ' + self._branch, style=colours['verna-faint'])
            if self._clean:
                left.append(' ' + g('ok'), style=colours['success'])
        self.query_one('#footer-left', Static).update(left)
        right = Text(no_wrap=True)
        if self.recent:
            count = len(self.recent)
            right.append(f'1–{count} resume   ' if count > 1 else '1 resume   ', style=colours['verna-faint'])
        right.append('f1 keys', style=colours['verna-faint'])
        self.query_one('#footer-right', Static).update(right)

    def on_resize(self, event) -> None:
        self.show_top()
        self.show_recent()

    def resume_key(self, key: str):
        """The conversation id for 1–3 (None when there is no such row)."""
        if key.isdigit() and 1 <= int(key) <= len(self.recent):
            return self.recent[int(key) - 1][0]
        return None

    # --- background --------------------------------------------------------

    def _load_branch(self) -> None:
        """Worker thread: read the folder's git branch (and whether it is clean) off the UI."""
        folder = str(self.app.session.folder)
        branch = git_branch(folder)
        if branch:
            clean = git_clean(folder)
            self.app.call_from_thread(self._set_branch, branch, clean)

    def _set_branch(self, branch: str, clean=None) -> None:
        self._branch = branch
        self._clean = clean
        self.show_footer()

    def _load_recent(self) -> None:
        """Worker thread: this folder's newest conversations."""
        listing = getattr(self.app.session.client, 'conversations', None)
        if listing is None:
            return
        try:
            rows = recent_rows(listing(self.app.session.folder) or [])
        except Exception:
            return
        if rows:
            self.app.call_from_thread(self._set_recent, rows)

    def _set_recent(self, rows) -> None:
        self.recent = rows
        self.show_recent()
        self.show_footer()

    def _load_night_shift(self) -> None:
        """Worker thread: the night shift's morning line (reads the newest replay report)."""
        line = self.app.morning_line()
        if line:
            self.app.call_from_thread(self._show_night_shift, line)

    def _show_night_shift(self, line: str) -> None:
        colours = self.colours()
        label, _sep, rest = line.partition(':')
        text = Text(no_wrap=True, overflow='ellipsis')
        text.append(label + ':', style=f"bold {colours['foreground']}")
        text.append(rest, style=colours['verna-muted'])
        widget = self.query_one('#night-shift', Static)
        widget.update(text)
        widget.display = True
