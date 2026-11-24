"""The full-screen Verna app (Textual) on top of an ``App.cli.session.Session``.

Every Session / HostClient call runs off the UI thread (Textual thread workers); results come
back with ``call_from_thread``. An engine owned by this process prints its diagnostics to
``sys.stdout``; while the app runs Textual captures those prints, and ``engine_log`` (the
CLI's log file) receives them, so they never reach the screen.
"""
import threading
import time

from textual import events
from textual.app import App
from textual.binding import Binding
from textual.reactive import reactive
from textual.screen import ModalScreen
from textual.theme import Theme

from App.cli import approvals, commands
from App.tui.bridge import ConfirmRequest, MenuRequest, RequestExpired, TurnEvent, TurnFinished, TurnRunner
from App.tui.chat import ChatScreen
from App.tui.modals import ConfirmModal, HelpModal, MenuModal, RequestModal
from App.tui.screens import PALETTE, HomeScreen

MODES = ('chat', 'auto', 'plan')
QUIT_PRESS_SECONDS = 2.0  # Ctrl+C twice on an empty box within this long quits.
clock = time.monotonic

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


def queued_note(text: str) -> str:
    return 'Queued: ' + ' '.join(str(text).split())[:80]


def backend_label(state: dict) -> str:
    return 'Strata' if state.get('backend') == 'strata' else 'llama.cpp'


class VernaApp(App):
    """``mode`` is the Tab-cycled turn mode ('chat', 'auto', 'plan'); ``deep_next`` asks for
    deep research on the next message only.

    The first message switches to the ``ChatScreen``; ``runner`` (a ``TurnRunner``) runs each
    turn on its own thread and posts its events back here. Messages sent while a turn runs
    wait in ``queued`` and go out, in order, when it ends."""

    CSS_PATH = 'theme.tcss'
    TITLE = 'Verna'
    ENABLE_COMMAND_PALETTE = True
    BINDINGS = [
        Binding('tab', 'cycle_mode', 'modes', priority=True, show=False),
        Binding('ctrl+d', 'quit_app', 'quit', priority=True, show=False),
        Binding('ctrl+c', 'ctrl_c', 'interrupt / quit', priority=True, show=False),
        Binding('f1', 'help', 'keys', priority=True, show=False),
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
        self.runner = TurnRunner(self, session)
        self.chat = None
        self.queued = []
        self._sending = False     # A submit is switching to the chat screen before its turn starts.
        self._unnoted = []        # Queued before the chat screen was up: their "Queued:" notes.
        self._request = None      # (open RequestModal, its reply) while an approval/menu waits.
        self._expired = set()     # Request ids the host closed before their dialog opened.
        self._last_ctrl_c = 0.0
        session.on_expired = self._on_expired  # Called from the Session's reader thread.
        self.turns_finished = 0
        self.context_max = None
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
        if (self.options.prompt or '').strip():  # `verna "fix the tests"`: send it once, now.
            # A worker task, not a callback: submit awaits the screen switch.
            self.run_worker(self.submit(self.options.prompt), group='initial-prompt', exit_on_error=False)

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
        if isinstance(state.get('context'), int) and state['context'] > 0:
            self.context_max = state['context']
            if self.chat is not None and self.chat.is_mounted and self.chat.statusbar.maximum is None:
                self.chat.statusbar.set_context(maximum=self.context_max)

    # --- turns ---------------------------------------------------------------

    async def on_prompt_input_submitted(self, message) -> None:
        message.input.clear()
        await self.submit(message.text)

    async def submit(self, text: str) -> None:
        """Send ``text`` as a message (after the running turn and the messages queued before it)."""
        if not str(text or '').strip():
            return
        if self.runner.busy or self.queued or self._sending:
            self.queue(text)
            return
        await self._send(text)

    def queue(self, text: str, *, first: bool = False) -> None:
        if first:
            self.queued.insert(0, text)
        else:
            self.queued.append(text)
        self._unnoted.append(text)  # Queued on the way to the chat screen: noted once it is up.
        self._note_queued()

    def _note_queued(self) -> None:
        if self.chat is None or not self.chat.is_mounted or not self.chat.is_attached:
            return
        for text in self._unnoted:
            self.chat.transcript.status(queued_note(text))
        self._unnoted.clear()

    async def _send(self, text: str, *, from_queue: bool = False) -> bool:
        """Start a turn for ``text`` now; False when there was nothing to send."""
        body, attachments = commands.parse_mentions(text, str(self.session.folder))
        if not body.strip() and not attachments:
            return False
        self._sending = True
        try:
            await self.show_chat()
        finally:
            self._sending = False
        if self.runner.busy:  # Another turn started while the screen switched.
            self.queue(text, first=from_queue)
            return True
        self.chat.begin_turn(text)
        self._note_queued()
        deep, self.deep_next = self.deep_next, False
        self.runner.start(body, attachments=attachments, mode=self.mode, deep=deep)
        return True

    async def show_chat(self) -> None:
        if self.chat is None or not self.chat.is_attached:
            self.chat = ChatScreen()
        if self.screen is not self.chat:
            await self.switch_screen(self.chat)

    def on_turn_event(self, message: TurnEvent) -> None:
        if self.chat is not None:
            self.chat.turn_event(message.event)

    # --- approvals and menus ---------------------------------------------------

    def on_confirm_request(self, message: ConfirmRequest) -> None:
        self.show_request(ConfirmModal(message.data), message.reply)

    def on_menu_request(self, message: MenuRequest) -> None:
        self.show_request(MenuModal(message.data), message.reply)

    def show_request(self, modal: RequestModal, reply) -> None:
        """Open ``modal`` over whatever is on screen (other dialogs and the palette close first);
        its answer goes to ``reply``."""
        if modal.request_id is not None and modal.request_id in self._expired:
            self._expired.discard(modal.request_id)  # Closed by the host before it got here.
            reply(modal.default)
            return
        while isinstance(self.screen, ModalScreen) and not isinstance(self.screen, RequestModal):
            self.pop_screen()

        def answered(answer, modal=modal):
            if self._request is not None and self._request[0] is modal:
                self._request = None
            reply(answer)

        self._request = (modal, reply)
        self.push_screen(modal, callback=answered)

    def close_request(self) -> None:
        """Deny / cancel the open approval or menu, if any."""
        if self._request is not None:
            modal, reply = self._request
            self._request = None
            reply(modal.default)
            modal.answer_default()

    def _on_expired(self, request_id) -> None:
        self.post_message(RequestExpired(request_id))

    def on_request_expired(self, message: RequestExpired) -> None:
        if self._request is not None and self._request[0].request_id == message.request_id:
            self.close_request()
        elif message.request_id is not None:
            self._expired.add(message.request_id)
        if self.chat is not None and self.chat.is_mounted:
            self.chat.transcript.status(approvals.EXPIRED_TEXT, 'warning')

    async def on_turn_finished(self, message: TurnFinished) -> None:
        self.turns_finished += 1
        self.close_request()  # Cancelled with a dialog open: its answer was already 'no' / None.
        self._expired.clear()
        if self.chat is not None:
            self.chat.turn_finished(message.result)
        self.runner.finish()  # Only now may the next turn start (see TurnRunner).
        self.refresh_state()
        while self.queued and not self.runner.busy and not self._sending:
            if await self._send(self.queued.pop(0), from_queue=True):
                break

    # --- actions -----------------------------------------------------------

    def check_action(self, action: str, parameters) -> bool | None:
        if action == 'cycle_mode' and isinstance(self.screen, ModalScreen):
            return False  # Tab moves focus inside dialogs and the command palette.
        return True

    def action_cycle_mode(self) -> None:
        self.mode = MODES[(MODES.index(self.mode) + 1) % len(MODES)] if self.mode in MODES else MODES[0]

    def action_help(self) -> None:
        if isinstance(self.screen, HelpModal):
            self.screen.dismiss()
        else:
            self.push_screen(HelpModal())

    def action_ctrl_c(self) -> None:
        """In a dialog: deny / close it. While busy: interrupt (as Esc). Text in the box: clear
        it. Empty box: press twice within two seconds to quit."""
        screen = self.screen
        if isinstance(screen, RequestModal):
            screen.answer_default()
            return
        if isinstance(screen, ModalScreen):
            self.pop_screen()
            return
        if self.runner.busy:
            if isinstance(screen, ChatScreen):
                screen.action_interrupt()
            return
        prompt = next(iter(screen.query('#prompt')), None)
        if prompt is not None and prompt.text:
            prompt.clear()
            self._last_ctrl_c = 0.0
            return
        now = clock()
        if self._last_ctrl_c and now - self._last_ctrl_c <= QUIT_PRESS_SECONDS:
            self.action_quit_app()
            return
        self._last_ctrl_c = now
        self.notify('Press Ctrl+C again to quit.', timeout=QUIT_PRESS_SECONDS)

    def action_quit_app(self) -> None:
        if self._request is not None:  # A waiting approval is answered 'no' (menus: cancelled).
            modal, reply = self._request
            self._request = None
            reply(modal.default)
        if self.runner.busy:  # Cancelling talks to the host: never on the UI thread.
            threading.Thread(target=self.runner.cancel, name='verna-tui-cancel', daemon=True).start()
        self.exit(return_code=0)
