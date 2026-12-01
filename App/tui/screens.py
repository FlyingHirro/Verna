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
from App.tui.widgets import PALETTE, CommandHints, PromptInput, palette

PLACEHOLDER = 'Ask anything… "Fix the failing tests"'
HINTS = (('tab', ' modes'), ('   ', ''), ('ctrl+p', ' commands'))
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
MODE_CLASSES = ('-chat', '-auto', '-plan')  # On the input panel: its bar takes the mode's colour.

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


def mode_line(app, colours: dict) -> Text:
    """'<Mode> · <model> · <backend>' (the line under the input on every screen)."""
    mode = app.mode
    line = Text(no_wrap=True, overflow='ellipsis')
    colour = colours.get('mode-' + mode, colours['verna-text'])
    line.append(MODE_LABELS.get(mode, mode.title()), style=f'bold {colour}')
    line.append(' · ', style=colours['verna-muted'])
    line.append(app.model_name or '…', style=colours['verna-text'])
    if app.backend_name:
        line.append(' · ', style=colours['verna-muted'])
        line.append(app.backend_name, style=colours['verna-muted'])
    return line


def show_mode(screen, panel_id: str) -> None:
    """Draw ``screen``'s mode line and give its input panel the mode's class (the bar colour)."""
    screen.query_one('#mode-line', Static).update(mode_line(screen.app, palette(screen.app)))
    panel = screen.query_one('#' + panel_id)
    panel.remove_class(*MODE_CLASSES)
    panel.add_class('-' + screen.app.mode)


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
        with Vertical(id='home'):
            yield Logo(id='logo')
            yield CommandHints(id='command-hints')
            with Vertical(id='input-panel'):
                yield PromptInput((self.app.options.prompt if self._prompt is None else self._prompt) or '', id='prompt', placeholder=PLACEHOLDER,
                               compact=True, highlight_cursor_line=False, soft_wrap=True)
                yield Static(id='mode-line')
            yield Static(id='hints')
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
        hints = Text(no_wrap=True)
        for key, label in HINTS:
            hints.append(key, style=colours['verna-text'])
            hints.append(label, style=colours['verna-muted'])
        self.query_one('#hints', Static).update(hints)
        self.show_tip()
        self.show_footer()

    def show_mode_line(self) -> None:
        show_mode(self, 'input-panel')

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
