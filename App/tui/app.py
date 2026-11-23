"""The full-screen Verna app (Textual) on top of an ``App.cli.session.Session``.

Every Session / HostClient call runs off the UI thread (Textual thread workers); results come
back with ``call_from_thread``. An engine owned by this process prints its diagnostics to
``sys.stdout``; while the app runs Textual captures those prints, and ``engine_log`` (the
CLI's log file) receives them, so they never reach the screen.
"""
from textual import events
from textual.app import App
from textual.binding import Binding
from textual.reactive import reactive
from textual.screen import ModalScreen
from textual.theme import Theme

from App.cli import commands
from App.tui.screens import PALETTE, HomeScreen

MODES = ('chat', 'auto', 'plan')

VERNA_DARK = Theme(
    name='verna-dark',
    primary='#f2a65a',
    secondary='#7aa2f7',
    accent='#f2a65a',
    foreground='#e4e7ee',
    background='#0e1016',
    surface='#151821',
    panel='#1a1e29',
    success='#9ece6a',
    warning='#e0af68',
    error='#f7768e',
    dark=True,
    variables=dict(PALETTE),
)


def backend_label(state: dict) -> str:
    return 'Strata' if state.get('backend') == 'strata' else 'llama.cpp'


class VernaApp(App):
    """``mode`` is the Tab-cycled turn mode ('chat', 'auto', 'plan'); ``deep_next`` asks for
    deep research on the next message only."""

    CSS_PATH = 'theme.tcss'
    TITLE = 'Verna'
    ENABLE_COMMAND_PALETTE = True
    BINDINGS = [
        Binding('tab', 'cycle_mode', 'modes', priority=True, show=False),
        Binding('ctrl+d', 'quit_app', 'quit', priority=True, show=False),
    ]

    mode = reactive('chat')
    model_name = reactive('')
    backend_name = reactive('')

    def __init__(self, session, options, *, connect=None, session_factory=None, engine_log=None):
        super().__init__()
        self.session = session
        self.options = options
        self.connect = connect
        self.session_factory = session_factory
        self.engine_log = engine_log
        self.deep_next = False
        self.set_reactive(VernaApp.mode, 'auto' if getattr(options, 'autonomous', False) else 'chat')
        self.register_theme(VERNA_DARK)
        self.theme = 'verna-dark'

    def get_theme_variable_defaults(self) -> dict:
        return dict(PALETTE)

    def on_mount(self) -> None:
        if self.engine_log is not None:
            self.begin_capture_print(self)
        self.push_screen(HomeScreen())
        self.refresh_state()

    def on_print(self, event: events.Print) -> None:
        """Engine diagnostics printed while the app runs go to the CLI's engine log."""
        try:
            self.engine_log.write(event.text)
            self.engine_log.flush()
        except (AttributeError, OSError, ValueError):
            pass

    # --- host state (off the UI thread) -------------------------------------

    def refresh_state(self) -> None:
        self.run_worker(self._load_state, thread=True, group='state', exclusive=True, exit_on_error=False)

    def _load_state(self) -> None:
        try:
            state = self.session.client.state() or {}
        except Exception:  # HostLost or anything else: best effort, the mode line keeps what it had.
            return
        self.call_from_thread(self._apply_state, state)

    def _apply_state(self, state: dict) -> None:
        self.model_name = commands.model_label(state.get('model'))
        self.backend_name = backend_label(state)

    # --- actions -----------------------------------------------------------

    def check_action(self, action: str, parameters) -> bool | None:
        if action == 'cycle_mode' and isinstance(self.screen, ModalScreen):
            return False  # Tab moves focus inside dialogs and the command palette.
        return True

    def action_cycle_mode(self) -> None:
        self.mode = MODES[(MODES.index(self.mode) + 1) % len(MODES)] if self.mode in MODES else MODES[0]

    def action_quit_app(self) -> None:
        self.exit(return_code=0)
