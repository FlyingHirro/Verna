"""Screens of the full-screen app. ``HomeScreen``: logo, input panel, hints, tip and footer."""
import random
import subprocess

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import Static

from App.cli import commands
from App.tui import logo
from App.tui.bars import HintLine
from App.tui.glyphs import g
from App.tui.finder import FinderSheet
from App.tui.widgets import PALETTE, PromptInput, palette

PLACEHOLDER = 'Ask anything… "Fix the failing tests"'
TIP_SECONDS = 15
TIPS = (
    'Type @ to attach a file',
    'Start a line with ! to run a shell command in this folder',
    'Press Tab to switch between Chat, Auto and Plan modes when the box is empty',
    'Plan mode lets Verna read and propose without changing anything',
    'Press ctrl+p to open the command palette',
    'Type / to list the commands; ↑↓ choose, Tab or Enter completes it',
    'Type /model to switch models and /effort to change thinking effort',
    'Press Esc to interrupt Verna while it works; press it again to give up',
    'Run verna -c to continue the latest conversation in this folder',
    'Run verna -p "..." to get one answer printed without opening the app',
    'Press F1 to see every key binding',
)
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


class Logo(Static):
    """The VERNA wordmark, big or compact for the terminal size: VER dim, NA in the brand colour."""

    def show(self, width: int, height: int, colours: dict) -> None:
        lines = logo.logo_lines(width, height)
        split = logo.SPLIT if len(lines) > 1 else logo.COMPACT_SPLIT
        text = Text(no_wrap=True, overflow='crop')
        for index, line in enumerate(lines):
            if index:
                text.append('\n')
            text.append(line[:split], style=colours['verna-ver'])
            text.append(line[split:], style=f"bold {colours['verna-na']}")
        self.update(text)


class HomeScreen(Screen):
    """Shown until a conversation starts (and after /new)."""

    def __init__(self, prompt=None, **kwargs):
        super().__init__(**kwargs)
        self._prompt = prompt  # None: the command line's prompt (`verna "..."`).
        self._tip_index = random.randrange(len(TIPS))
        self._branch = ''

    def compose(self) -> ComposeResult:
        yield Static(id='home-top')
        with Vertical(id='home'):
            yield Logo(id='logo')
            yield FinderSheet(id='finder')
            with Vertical(id='dock'):
                with Horizontal(id='prompt-row'):
                    yield Static(id='sigil')
                    yield PromptInput((self.app.options.prompt if self._prompt is None else self._prompt) or '',
                                      id='prompt', placeholder=PLACEHOLDER, compact=True,
                                      highlight_cursor_line=False, soft_wrap=True)
            yield HintLine('home', id='hints')
            yield Static(id='tip')
            yield Static(id='night-shift')
        with Horizontal(id='footer'):
            yield Static(id='footer-left')
            yield Static(id='footer-right')

    def on_mount(self) -> None:
        self.restyle()
        for name in ('mode', 'model_name', 'backend_name'):
            self.watch(self.app, name, lambda _value: self.show_mode_line(), init=False)
        self.app.theme_changed_signal.subscribe(self, lambda _theme: self.restyle())
        self.set_interval(TIP_SECONDS, self.next_tip)
        self.query_one('#prompt', PromptInput).focus()
        self.run_worker(self._load_branch, thread=True, group='home-branch', exit_on_error=False)
        if hasattr(self.app, 'morning_line'):
            self.run_worker(self._load_night_shift, thread=True, group='home-night-shift', exit_on_error=False)

    # --- drawing -----------------------------------------------------------

    def colours(self) -> dict:
        variables = getattr(self.app, 'theme_variables', None) or {}
        return {name: variables.get(name) or value for name, value in PALETTE.items()}

    def restyle(self) -> None:
        """(Re)draw every styled line, e.g. after a theme change."""
        colours = self.colours()
        self.query_one(Logo).show(self.app.size.width, self.app.size.height, colours)
        self.show_mode_line()
        self.show_tip()
        self.show_footer()

    def show_mode_line(self) -> None:
        show_sigil(self)
        self.query_one('#hints', HintLine).show(self.app.mode, 'idle')
        self.show_top()

    def show_top(self) -> None:
        colours = palette(self.app)
        left = Text(no_wrap=True)
        left.append(g('mark') + ' ', style=colours['primary'])
        left.append('verna', style=f"bold {colours['foreground']}")
        label = ' · '.join(p for p in (self.app.model_name, self.app.backend_name) if p)
        right = Text(label, style=colours['verna-muted'], no_wrap=True)
        self.query_one('#home-top', Static).update(top_line(max(20, self.app.size.width - 4), left, right))

    def show_tip(self) -> None:
        colours = self.colours()
        tip = Text(no_wrap=True, overflow='ellipsis')
        tip.append('● ', style=colours['verna-na'])
        tip.append('Tip', style=f"bold {colours['verna-text']}")
        tip.append('  ' + TIPS[self._tip_index], style=colours['verna-muted'])
        self.query_one('#tip', Static).update(tip)

    def next_tip(self) -> None:
        self._tip_index = (self._tip_index + 1) % len(TIPS)
        self.show_tip()

    def show_footer(self) -> None:
        colours = self.colours()
        session = self.app.session
        left = Text(no_wrap=True, overflow='ellipsis')
        left.append(str(session.folder), style=colours['verna-muted'])
        if self._branch:
            left.append(':', style=colours['verna-muted'])
            left.append(self._branch, style=colours['verna-text'])
        self.query_one('#footer-left', Static).update(left)
        right = Text(no_wrap=True)
        right.append('verna ', style=colours['verna-text'])
        right.append(_version(), style=colours['verna-muted'])
        right.append(' · ', style=colours['verna-muted'])
        right.append('engine: ' + commands.owner_label(session.connection), style=colours['verna-muted'])
        self.query_one('#footer-right', Static).update(right)

    def on_resize(self, event) -> None:
        self.query_one(Logo).show(self.app.size.width, self.app.size.height, self.colours())
        self.show_top()

    # --- background --------------------------------------------------------

    def _load_branch(self) -> None:
        """Worker thread: read the folder's git branch without blocking the UI."""
        branch = git_branch(str(self.app.session.folder))
        if branch:
            self.app.call_from_thread(self._set_branch, branch)

    def _set_branch(self, branch: str) -> None:
        self._branch = branch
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
        text.append(label + ':', style=f"bold {colours['verna-text']}")
        text.append(rest, style=colours['verna-muted'])
        widget = self.query_one('#night-shift', Static)
        widget.update(text)
        widget.display = True
