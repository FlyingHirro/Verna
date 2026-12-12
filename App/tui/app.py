"""The full-screen Verna app (Textual) on top of an ``App.cli.session.Session``.

Every Session / HostClient call runs off the UI thread, on daemon threads (``in_thread``; never
Textual thread workers, which quitting would wait for); results come back with
``call_from_thread``. An engine owned by this process prints its diagnostics to
``sys.stdout``; while the app runs Textual captures those prints, and ``engine_log`` (the
CLI's log file) receives them, so they never reach the screen.

Slash commands typed in the prompt go through ``App.cli.commands.dispatch`` (in a worker) with
a ``ReplContext`` whose ``pick`` opens a ``PickerModal`` and blocks that worker until it is
answered; a few commands are the app's own (``TUI_COMMANDS``). ``!command`` runs in the folder
and its output goes with the next message.
"""
import json
import threading
import time
from pathlib import Path

from textual import events
from textual.app import App
from textual.binding import Binding
from textual.message import Message
from textual.reactive import reactive
from textual.screen import ModalScreen
from textual.theme import Theme

from App.cli import approvals, commands
from App.cli import reconnect as shared_reconnect
from App.cli.client import HostLost
from App.tui import RESTART_EXIT_CODE, cost, glance
from App.tui.bridge import ConfirmRequest, MenuRequest, RequestExpired, TurnEvent, TurnFinished, TurnRunner
from App.tui.changes import ChangesModal, UndoModal, changed_rows, changed_tasks, count_files
from App.tui.chat import ChatScreen
from App.tui.cards import ApprovalCard, Card, MenuCard, PlanCard
from App.tui.modals import HelpModal
from App.tui import pickers
from App.tui.pickers import (ListModal, PickerModal,
                             SkillsModal)
from App.tui.screens import HomeScreen, git_branch
from App.tui.widgets import CONTINUE_TEXT, PALETTE

MODES = ('chat', 'auto', 'plan')
QUIT_PRESS_SECONDS = 2.0  # Ctrl+C twice on an empty box within this long quits.
SHELL_CONTEXT_LIMIT = 20000  # A !command's output kept for the next message.
WAIT_TEXT = 'The engine is shutting down; waiting to take over…'
LOST_TEXT = 'Lost the connection to the Verna engine. Reconnecting…'
HISTORY_PAGES = 200  # Export reads at most this many history pages.
IDLE_POLL_SECONDS = 1.0  # Between turns, events that arrived meanwhile (model switches) are read this often.
clock = time.monotonic

VERNA_DARK = Theme(  # DESIGN.md "Grafite".
    name='verna-dark',
    primary='#acbafa',
    secondary='#acbafa',
    accent='#acbafa',
    foreground='#e9e7e2',
    background='#181b20',
    surface='#1e2229',
    panel='#282e38',
    success='#8fc9ae',
    warning='#dcc28b',
    error='#ed9d9d',
    dark=True,
    variables=dict(PALETTE),
)
VERNA_LIGHT = Theme(  # DESIGN.md "Papel".
    name='verna-light',
    primary='#4e5ea3',
    secondary='#4e5ea3',
    accent='#4e5ea3',
    foreground='#292d37',
    background='#faf9f6',
    surface='#f1f0ed',
    panel='#e7e7e5',
    success='#3d7a5a',
    warning='#8a6512',
    error='#ad3549',
    dark=False,
    variables={'verna-text': '#292d37', 'verna-muted': '#5e6370',
               'verna-faint': '#666b78', 'verna-dock': '#f1f0ed', 'verna-sheet': '#ffffff',
               'verna-highlight': '#e7e7e5', 'mode-chat': '#4e5ea3', 'mode-auto': '#3d7a5a', 'mode-plan': '#8a6512',
               'diff-add': '#2f7a52', 'diff-del': '#ad3549'},
)
VERNA_CONTRAST = Theme(
    name='verna-contrast',
    primary='#ffffff',
    secondary='#5fd7ff',
    accent='#ffffff',
    foreground='#ffffff',
    background='#000000',
    surface='#0c0c0c',
    panel='#1c1c1c',
    success='#5fff5f',
    warning='#ffd700',
    error='#ff5f5f',
    dark=True,
    variables={'verna-text': '#ffffff', 'verna-muted': '#d0d0d0',
               'verna-faint': '#bcbcbc', 'verna-dock': '#0c0c0c', 'verna-sheet': '#1c1c1c',
               'verna-highlight': '#303030', 'mode-chat': '#ffffff', 'mode-auto': '#5fff5f', 'mode-plan': '#ffd700',
               'diff-add': '#5fff5f', 'diff-del': '#ff5f5f'},
)
THEMES = {theme.name: theme for theme in (VERNA_DARK, VERNA_LIGHT, VERNA_CONTRAST)}
THEME_LABELS = {'verna-dark': 'Verna dark', 'verna-light': 'Verna light', 'verna-contrast': 'Verna high contrast'}
THEME_ALIASES = {'dark': 'verna-dark', 'light': 'verna-light', 'contrast': 'verna-contrast',
                 'high-contrast': 'verna-contrast', 'hc': 'verna-contrast'}
DEFAULT_THEME = 'verna-dark'
TUI_COMMAND_HELP = (  # The full-screen app's own slash commands: (name, arguments, what it does).
    ('theme', '[dark|light|contrast]', 'switch the colour theme'),
    ('backend', '[llamacpp|strata]', 'switch the inference backend: llama.cpp or Strata'),
    ('copy', '', 'copy the last answer'),
    ('export', '', 'write the conversation to a Markdown file here'),
    ('sessions', '', "this folder's conversations (Ctrl+L)"),
    ('files', '', 'attach a file (@)'),
    ('glance', '', 'session details, changes and running commands (Ctrl+G)'),
    ('side', '', 'same as /glance'),
    ('keys', '', 'every key binding (F1)'),
    ('changes', '', 'files changed in this conversation, with diffs'),
    ('undo', '', 'restore files Verna changed'),
    ('restart', '', 'relaunch Verna so its own code changes take effect'),
    ('cost', '', 'model rounds of this conversation: tokens, cache reuse, time, why it re-read'),
    ('keep', '[note]', 'keep the last finished task as a night-shift replay case'),
    ('continue', '', 'resume the answer that was stopped or cut short (Ctrl+R)'),
)
TUI_COMMANDS = tuple(name for name, _args, _what in TUI_COMMAND_HELP)
TUI_HELP = 'Full-screen app\n' + '\n'.join(
    f"  {('/' + name + (' ' + args if args else '')).ljust(24)} {what}" for name, args, what in TUI_COMMAND_HELP)


def settings_path() -> Path:
    from tools.toolkit_support import DATA_DIR
    return Path(DATA_DIR) / 'cli-tui.json'


def load_settings() -> dict:
    try:
        data = json.loads(settings_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_settings(**values) -> None:
    data = load_settings()
    data.update(values)
    path = settings_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2), encoding='utf-8')
    except OSError:
        pass


def crash_log_path() -> Path:
    """The same file the CLI's engine log writes to: DATA_DIR/cli-logs/verna-<pid>.log."""
    import os
    return settings_path().parent / 'cli-logs' / f'verna-{os.getpid()}.log'


LOG_KEEP_DAYS = 14


def prune_logs(now=None) -> None:
    """One log per process was never cleaned up: drop CLI logs older than LOG_KEEP_DAYS."""
    folder = crash_log_path().parent
    limit = (now or time.time()) - LOG_KEEP_DAYS * 86400
    try:
        for path in folder.glob('verna-*.log'):
            try:
                if path.stat().st_mtime < limit:
                    path.unlink()
            except OSError:
                pass
    except OSError:
        pass


def log_crash(error: BaseException) -> None:
    """Append ``error``'s traceback to the crash log, flushed to disk. Never raises: a logging
    failure must not hide the crash it was recording."""
    import os
    import traceback
    try:
        text = ''.join(traceback.format_exception(type(error), error, error.__traceback__))
        path = crash_log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'a', encoding='utf-8') as handle:
            handle.write(f"[tui crash] {time.strftime('%Y-%m-%d %H:%M:%S')}\n{text}")
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        pass


def replays_root() -> Path:
    """DATA_DIR/replays, beside the settings file (the night shift's cases and reports)."""
    return settings_path().parent / 'replays'


def night_shift_text() -> str:
    """The home screen's morning line: the newest replay report's summary when it has not been
    shown yet ('' otherwise); showing it marks it as seen."""
    from App import night_shift
    line, name = night_shift.morning_line(replays_root(), load_settings().get('night_shift_seen'))
    if name:
        save_settings(night_shift_seen=name)
    return line


def theme_name(text: str):
    """'light', 'verna-light' or 'Verna light' -> 'verna-light'; None when unknown."""
    key = str(text or '').strip().lower().replace(' ', '-')
    if key in THEMES:
        return key
    if key.startswith('verna-'):
        key = key[len('verna-'):]
    return THEME_ALIASES.get(key.replace('_', '-'))


def split_command(text: str):
    """('model', 'qwen') for '/model qwen'; (None, '') when ``text`` is not a slash command
    (the same rule as ``commands.dispatch``)."""
    line = str(text or '').strip()
    if not line.startswith('/') or len(line) < 2 or line[1].isspace():
        return None, ''
    name, arg = (line[1:].split(None, 1) + [''])[:2]
    return name.lower(), arg.strip()


def _default_session_factory(connection, folder, options):
    from App.cli.session import Session
    return Session(connection, folder, options)


def export_markdown(title: str, folder, items) -> str:
    names = {'user': 'You', 'assistant': 'Verna'}
    lines = [f'# {title}', '', f"_Exported from Verna on {time.strftime('%Y-%m-%d %H:%M')} · {folder}_", '']
    for item in items:
        role = item.get('role') if isinstance(item, dict) else None
        content = str(item.get('content') or '').strip() if role in names else ''
        if content:
            lines += [f'## {names[role]}', '', content, '']
    return '\n'.join(lines).rstrip() + '\n'


def queued_note(text: str) -> str:
    return 'Queued: ' + ' '.join(str(text).split())[:80]


def backend_label(state: dict) -> str:
    return 'Strata' if state.get('backend') == 'strata' else 'llama.cpp'


BACKENDS = (('llamacpp', 'llama.cpp'), ('strata', 'Strata'))  # /backend: (host name, label).
BACKEND_ALIASES = {'llamacpp': 'llamacpp', 'llama.cpp': 'llamacpp', 'llama': 'llamacpp', 'strata': 'strata'}
NO_PRESETS = 'No Strata presets are saved yet. Create one in Strata, or pick one in the desktop Settings.'


def shown_permission(level, mode):
    """The level a turn in ``mode`` actually runs at. The host raises autonomous runs to yolo
    (``permissions.autonomous_level``) unless the session is read-only, so the session line says
    so instead of showing the session's own setting."""
    from tools import permissions
    level = level or 'ask'
    if mode == 'auto' and permissions.normalize(level) != permissions.READ_ONLY:
        return 'yolo (auto mode)'
    return level


MUTATING = frozenset({'new', 'clear', 'resume', 'sessions', 'model', 'effort', 'permissions', 'rename',
                      'auto', 'undo', 'backend', 'restart', 'keep'})  # Wait for the running turn (read-only commands run at once).


class QueuedAction:
    """A palette / key action that changes the session, queued while a turn runs."""

    def __init__(self, label: str, run):
        self.label = label
        self.run = run

    def __str__(self) -> str:
        return self.label


class EngineLost(Message):
    """The Session's host went away or is closing (posted from its reader thread)."""


class VernaApp(App):
    """``mode`` is the Tab-cycled turn mode ('chat', 'auto', 'plan'); ``deep_next`` asks for
    deep research on the next message only.

    The first message switches to the ``ChatScreen``; ``runner`` (a ``TurnRunner``) runs each
    turn on its own thread and posts its events back here. Messages sent while a turn runs
    wait in ``queued`` and go out, in order, when it ends. Sessions made by a reconnect are in
    ``created`` (``run_tui`` closes them and their connections)."""

    CSS_PATH = 'theme.tcss'
    TITLE = 'Verna'
    ENABLE_COMMAND_PALETTE = False  # Ctrl+P opens the finder on commands instead.
    BINDINGS = [
        Binding('tab', 'cycle_mode', 'modes', priority=True, show=False),
        Binding('ctrl+d', 'quit_app', 'quit', priority=True, show=False),
        Binding('ctrl+c', 'ctrl_c', 'interrupt / quit', priority=True, show=False),
        Binding('f1', 'help', 'keys', priority=True, show=False),
        Binding('ctrl+p', "open_finder('/')", 'finder', priority=True, show=False),
        Binding('ctrl+g', 'toggle_glance', 'glance', priority=True, show=False),
        Binding('ctrl+b', 'toggle_glance', 'glance', priority=True, show=False),
        Binding('ctrl+l', 'sessions', 'sessions', priority=True, show=False),
        Binding('ctrl+k', 'model', 'model', priority=True, show=False),
    ]
    MODAL_BLOCKED = frozenset({'cycle_mode', 'toggle_glance', 'sessions', 'model'})

    mode = reactive('chat')
    model_name = reactive('')
    backend_name = reactive('')

    def __init__(self, session, options, *, connect=None, session_factory=None, engine_log=None):
        super().__init__()
        self.session = session
        self.options = options
        self.connect = connect
        self.session_factory = session_factory or _default_session_factory
        self.engine_log = engine_log
        self.deep_next = False
        self.runner = TurnRunner(self, session)
        self.chat = None
        self._changes_gen = 0
        self._state_gen = 0
        self._host_threads = set()  # Daemon threads making host calls (see in_thread).
        self._threads_lock = threading.Lock()
        self.changes_count = None  # Files changed in this conversation (None: unknown).
        self.changed_files = []    # [(state, path, added, removed)] for Glance.
        self.queued = []
        self.created = []         # Sessions made by reconnecting (closed by run_tui).
        self.cmd_state = {}       # ctx_used, ctx_max, rate, skills: what /status and /context read.
        self.ctx = commands.ReplContext(session=session, state=self.cmd_state, pick=self.pick, say=self._say)
        self.shell_context = []   # !command outputs that go with the next message.
        self.last_answer = ''
        self.conversation_title = ''
        self.active_skills = []
        self.branch = ''
        self._sending = False     # A submit is switching to the chat screen before its turn starts.
        self._unnoted = []        # Queued before the chat screen was up: their "Queued:" notes.
        self._request = None      # (waiting Card, its reply) while an approval/menu waits.
        self._waiting = []        # [(Card, reply)] that arrived while one was open: shown next, in order.
        self._local_card = None   # A card of the app's own (a plan-mode turn's), not a host request.
        self._custom_for = None   # The menu card the next submitted line answers.
        self._finder_cache = {}   # 'files' / 'conversations' -> rows (None while loading).
        self.plan_steps = []      # The conversation's latest update_plan steps (Glance's PLAN).
        self.glance_closed = False  # Hiro closed Glance: plans stop opening it.
        self._expired = set()     # Request ids the host closed before their dialog opened.
        self._last_ctrl_c = 0.0
        self._quitting = False
        self._reconnecting = False
        self._inflight = 0        # Counted command / picker / !shell work (see work()).
        self._own_switch = None   # The backend this terminal is switching to (its toast comes from /backend).
        self._hook(session)
        self.turns_finished = 0
        self.context_max = None
        self.cost_rounds = []     # This conversation's model rounds seen here (App.tui.cost), oldest first.
        self.cost_turn = 0        # Turns sent from here; rounds are tagged with it.
        self._morning = None      # The night-shift line for home screens (None: not read yet).
        self.set_reactive(VernaApp.mode, 'auto' if getattr(options, 'autonomous', False) else 'chat')
        for theme in THEMES.values():
            self.register_theme(theme)
        saved = load_settings().get('theme')
        self.theme = saved if saved in THEMES else DEFAULT_THEME

    def _hook(self, session) -> None:
        session.on_expired = self._on_expired  # Called from the Session's reader thread.
        session.on_lost = self._on_lost

    def morning_line(self) -> str:
        """The night-shift summary for this run's home screens (read once, from a worker thread)."""
        if self._morning is None:
            try:
                self._morning = night_shift_text()
            except Exception:  # A broken report must never break the home screen.
                self._morning = ''
        return self._morning

    def get_theme_variable_defaults(self) -> dict:
        return dict(PALETTE)

    def on_mount(self) -> None:
        if self.engine_log is not None:
            self.begin_capture_print(self)
        self.push_screen(HomeScreen())
        self.refresh_state()
        self.refresh_changes()
        self.in_thread(self._load_branch, 'branch')
        self.set_interval(IDLE_POLL_SECONDS, self.apply_idle_events)
        self.theme_changed_signal.subscribe(self, lambda _theme: self.refresh_info())
        if (self.options.prompt or '').strip():  # `verna "fix the tests"`: send it once, now.
            # A worker task, not a callback: submit awaits the screen switch.
            self.run_worker(self.submit(self.options.prompt), group='initial-prompt', exit_on_error=False)
        elif self.options.resume is True and commands.current_conversation(self.session) is None:
            self.call_after_refresh(self.open_finder, '#')  # `verna -r` without an id: pick a chat.

    def _handle_exception(self, error: Exception) -> None:
        """An unhandled error ends the app, and Textual prints its traceback only to the
        terminal, where the next shell prompt or a restart scrolls it away. Keep a plain copy
        in the CLI log (``DATA_DIR/cli-logs/verna-<pid>.log``) first."""
        log_crash(error)
        self.crashed = True
        super()._handle_exception(error)

    def on_print(self, event: events.Print) -> None:
        """Engine diagnostics printed while the app runs go to the CLI's engine log."""
        try:
            self.engine_log.write(event.text)
            self.engine_log.flush()
        except (AttributeError, OSError, ValueError):
            pass

    def _say(self, text: str) -> None:
        """``ReplContext.say`` (from a command worker): progress such as 'Loading <model>…'."""
        self._from_worker(self.notify, str(text), timeout=4)

    # --- host state (off the UI thread) -------------------------------------

    def refresh_state(self) -> None:
        self._state_gen += 1
        generation = self._state_gen
        self.in_thread(lambda: self._load_state(generation), 'state')

    def _load_state(self, generation: int | None = None) -> None:
        session = self.session
        client = session.client
        try:
            state = client.state() or {}
        except Exception:  # HostLost or anything else: best effort, the mode line keeps what it had.
            return
        extra = {}
        try:
            skills = client.skills() or {}
            extra['skills'] = [str(s.get('name') or '?') if isinstance(s, dict) else str(s)
                               for s in skills.get('active') or []]
        except Exception:
            pass
        cid = commands.current_conversation(session)
        extra['title'] = ''
        if cid is not None:
            try:
                for conv in client.conversations(session.folder) or []:
                    if isinstance(conv, dict) and conv.get('id') == cid:
                        extra['title'] = str(conv.get('titulo') or conv.get('title') or '')
                        break
            except Exception:
                pass
            extra['title'] = extra['title'] or f'Conversation {cid}'
        self._from_worker(self._apply_state, state, extra, generation)

    def _apply_state(self, state: dict, extra: dict | None = None, generation: int | None = None) -> None:
        if generation is not None and generation != self._state_gen:
            return  # A newer read was asked for: it wins.
        extra = extra or {}
        self.model_name = commands.model_label(state.get('model'))
        self.backend_name = backend_label(state)
        if isinstance(state.get('context'), int) and state['context'] > 0:
            self.context_max = state['context']
            self.cmd_state.setdefault('ctx_max', self.context_max)
            if self.chat is not None and self.chat.is_mounted and self.chat.ribbon.maximum is None:
                self.chat.ribbon.set_context(maximum=self.context_max)
        if 'skills' in extra:
            self.active_skills = extra['skills']
            self.cmd_state['skills'] = extra['skills']
        if 'title' in extra:
            self.conversation_title = extra['title']
        self.refresh_info()

    def _load_branch(self) -> None:
        branch = git_branch(str(self.session.folder))
        if branch:
            self._from_worker(self._set_branch, branch)

    def _set_branch(self, branch: str) -> None:
        self.branch = branch
        self.refresh_info()

    # --- Glance (session details) ---------------------------------------------------

    def side_info(self) -> dict:
        """What Glance shows (App.tui.glance.glance_columns)."""
        from App.verna_cli import VERSION
        session = self.session
        folder = glance.short_folder(str(session.folder)) + (f':{self.branch}' if self.branch else '')
        rounds = [r for r in self.cost_rounds if r['turn'] == self.cost_turn]
        misses = [r.get('cache_miss') for r in rounds if r.get('cache_miss')]
        return {
            'title': self.conversation_title or 'New conversation',
            'used': self.cmd_state.get('ctx_used'),
            'maximum': self.cmd_state.get('ctx_max') or self.context_max,
            'cached': cost.cached_share(rounds[-1]) if rounds else None,
            'cache_miss': misses[-1] if misses else None,
            'changes_count': self.changes_count,
            'changes': list(self.changed_files),
            'services': self.chat.services.lines() if self.chat is not None else [],
            'model': self.model_name or '…',
            'backend': self.backend_name,
            'effort': getattr(session, 'effort', None) or 'default',
            'permission': shown_permission(getattr(session, 'permission', None), self.mode),
            'mode': self.mode,
            'memory': self._memory_mode(),
            'skills': list(self.active_skills),
            'engine': commands.owner_label(session.connection),
            'folder': folder,
            'version': VERSION,
            'plan': list(self.plan_steps),
        }

    def _memory_mode(self):
        """Checked once: whether embeddings are set up only changes through --setup."""
        if getattr(self, '_memory_mode_text', None) is None:
            try:
                from tools import memory
                self._memory_mode_text = memory.mode()
            except Exception:  # The session panel must never break the chat.
                self._memory_mode_text = ''
        return self._memory_mode_text

    def refresh_info(self) -> None:
        chat = self.chat
        if chat is None or not chat.is_mounted:
            return
        try:
            chat.ribbon.set_title(self.conversation_title)
            chat.glance.show(self.side_info())
        except Exception:  # Glance must never break the chat.
            pass

    def glance_open(self) -> bool:
        return self.chat is not None and self.chat.is_mounted and self.screen is self.chat and self.chat.glance.display

    def action_toggle_glance(self) -> None:
        chat = self.chat
        if chat is None or not chat.is_mounted or self.screen is not chat:
            return
        chat.glance.display = not chat.glance.display
        self.glance_closed = not chat.glance.display  # Closed by hand: a new plan won't reopen it.
        if chat.glance.display:
            self.refresh_info()
            self.in_thread(self._load_change_counts, 'glance-diffs')
        chat.show_hints()

    def _load_change_counts(self) -> None:
        """Glance opened: the changed files with their +/- counts (diffs fetched off the UI thread)."""
        try:
            data = self.session.client.changes(diffs=True)
        except Exception:
            return
        self._from_worker(self._set_changed_files, changed_rows(data, with_counts=True))

    def _set_changed_files(self, rows) -> None:
        self.changed_files = rows
        self.refresh_info()

    # --- input: messages, slash commands, !shell ----------------------------------

    async def on_prompt_input_submitted(self, message) -> None:
        message.input.clear()
        card = self._custom_for
        if card is not None and not card.done:
            card.answer(message.text.strip() or None)
            return
        await self.handle_line(message.text)

    def run_command_line(self, line: str) -> None:
        """Run ``line`` as if typed (the palette and key bindings)."""
        self.call_later(self.handle_line, line)

    def prefill(self, text: str) -> None:
        """Put ``text`` in the prompt to finish typing (e.g. '/rename ')."""
        prompt = next(iter(self.screen.query('#prompt')), None)
        if prompt is not None:
            prompt.load_text(text)
            prompt.move_cursor(prompt.document.end)
            prompt.focus()

    def must_wait(self) -> bool:
        """A turn runs (or is starting, or the engine is being reconnected), or earlier lines
        still wait: changing commands queue behind them."""
        return bool(self.runner.busy or self._sending or self._reconnecting or self.queued or self._inflight)

    async def handle_line(self, text: str, *, from_queue: bool = False) -> None:
        if not str(text or '').strip():
            return
        name, arg = split_command(text)
        changes = text.startswith('!') or name in MUTATING
        if changes and not from_queue and self.must_wait():
            self.queue(text)  # Runs, in order, after the turn.
            return
        if text.startswith('!'):
            await self.run_shell_line(text[1:].strip())
            return
        if name is None or name in commands.PASSTHROUGH:
            await self.submit(text)  # /skill and /skills go to Verna unchanged.
            return
        if name in TUI_COMMANDS:
            self.tui_command(name, arg)
        elif name == 'deep':
            self.action_toggle_deep()
        elif name == 'resume' and not arg:
            self.action_sessions(from_queue=True)
        elif name == 'effort' and not arg:
            self.work(self._effort_picker)
        elif name == 'permissions' and not arg:
            self.work(self._permission_picker)
        else:
            self.work(lambda: self._command(name, text))

    # Work that changes the session (commands, pickers, !shell) is counted in ``_inflight``;
    # queued lines wait until it is done, so they run in order.

    def work(self, fn) -> None:
        """Run ``fn`` in a thread worker, counted until it ends."""
        self._inflight += 1

        def run():
            try:
                fn()
            finally:
                self._from_worker(self._end_work)

        self.in_thread(run, 'command')

    def in_thread(self, fn, name: str = 'host') -> threading.Thread:
        """Run ``fn`` (host calls, which can block for minutes) on a daemon thread, as the
        TurnRunner does. Never a Textual thread worker: ``App.run`` waits for those when it
        exits, so a slow /model or reconnect would hold up quitting."""
        def run():
            try:
                fn()
            except Exception:  # A failing background call must not end the app.
                pass
            finally:
                with self._threads_lock:
                    self._host_threads.discard(thread)

        thread = threading.Thread(target=run, name=f'verna-tui-{name}', daemon=True)
        with self._threads_lock:
            self._host_threads.add(thread)
        thread.start()
        return thread

    def background_busy(self) -> bool:
        """Some call started by ``in_thread`` is still running (tests wait on this)."""
        with self._threads_lock:
            return bool(self._host_threads)

    def _from_worker(self, callback, *args, **kwargs):
        """``call_from_thread`` that is a no-op once the app has stopped."""
        if not self.is_running:
            return None
        try:
            return self.call_from_thread(callback, *args, **kwargs)
        except Exception:
            return None

    def _end_work(self) -> None:
        self._inflight = max(0, self._inflight - 1)
        if not self._inflight:
            self.call_later(self._drain_queue)

    def tui_command(self, name: str, arg: str) -> None:
        if name == 'theme':
            if not arg:
                self.action_theme()
            elif theme_name(arg):
                self.set_theme(theme_name(arg))
            else:
                self.notify(f"Unknown theme {arg}. Choose: dark, light, contrast.", severity='warning')
        elif name == 'copy':
            self.action_copy()
        elif name == 'export':
            self.action_export()
        elif name == 'sessions':
            self.action_sessions(from_queue=True)
        elif name == 'files':
            self.action_files()
        elif name in ('side', 'glance'):
            self.action_toggle_glance()
        elif name == 'keys':
            self.action_help()
        elif name == 'changes':
            self.action_changes()
        elif name == 'undo':
            self.action_undo(from_queue=True)  # handle_line already queued it while busy.
        elif name == 'backend':
            self.action_backend(arg, from_queue=True)
        elif name == 'restart':
            self.action_restart()
        elif name == 'cost':
            self.call_later(self.show_cost)
        elif name == 'keep':
            self.work(lambda: self._keep(arg))
        elif name == 'continue':
            self.continue_answer(typed=True)

    def continue_answer(self, *, typed: bool = False) -> bool:
        """Ctrl+R, the Continue control and /continue: send ``CONTINUE_TEXT`` as a message, the
        way typing it and pressing Enter does, so the host resumes the stopped turn's saved
        progress (``App.task_checkpoint.is_resume_request``). The key and the control work only
        while the newest turn's offer stands (``typed``, /continue, sends it anyway); nothing
        happens while a turn runs or a card waits. True when it was sent."""
        chat = self.chat
        live = chat is not None and chat.is_mounted
        if self.runner.busy or self._sending:
            if typed:
                self.notify('A turn is running: Continue works once it stops.', severity='warning', timeout=3)
            return False
        if self.active_card() is not None:
            if typed:
                self.notify('Answer the waiting card first.', severity='warning', timeout=3)
            return False
        if not typed and not (live and chat.continue_offered):
            return False
        if live:
            chat.retire_continue()  # At once: a second press must not send it twice.
        self.run_command_line(CONTINUE_TEXT)
        return True

    async def show_cost(self) -> None:
        """``/cost``: this conversation's model rounds as a table (never reaches the model)."""
        await self.show_chat()
        self.chat.transcript.command_output(cost.table(self.cost_rounds))

    def _keep(self, note: str) -> None:
        """Worker: save the conversation's last finished task as a night-shift case."""
        from App import night_shift
        try:
            text = night_shift.keep_command(commands.current_conversation(self.session), self.session.folder,
                                            note, root=replays_root())
        except Exception as exc:  # A failing command must not end the app.
            text = f'Not kept: {type(exc).__name__}: {exc}'
        self._from_worker(self._command_done, 'keep', '/keep', commands.CommandResult(text))

    # Command workers (threads): host calls happen here, never on the UI thread.

    def _command(self, name: str, line: str) -> None:
        history = None
        try:
            result = commands.dispatch(line, self.ctx)
            if name == 'resume' and result is not None and result.refresh:
                history = self._fetch_history()
        except HostLost:
            self._from_worker(self._lost_during_command)
            return
        except Exception as exc:  # A failing command must not end the app.
            result = commands.CommandResult(f'The command failed: {type(exc).__name__}: {exc}')
        self._from_worker(self._command_done, name, line, result, history)

    def _effort_picker(self) -> None:
        try:
            data = self.session.client.thinking() or {}
        except HostLost:
            self._from_worker(self._lost_during_command)
            return
        except Exception as exc:
            self._from_worker(self.notify, f'Could not read the effort levels: {exc}', severity='error')
            return
        values = [str(o['value']) for o in data.get('options') or [] if isinstance(o, dict) and o.get('value')]
        if not values:
            self._from_worker(self._command_done, 'effort', '/effort',
                                  commands.CommandResult('This model does not offer thinking levels.'), None)
            return
        current = getattr(self.session, 'effort', None) or data.get('current')
        index = self.pick('Thinking effort', [('* ' if v == current else '  ') + v for v in values])
        if index is not None:
            self._command('effort', f'/effort {values[index]}')

    def _permission_picker(self) -> None:
        from tools import permissions
        levels = list(permissions.LEVELS)
        current = getattr(self.session, 'permission', None)
        index = self.pick('Permission level for this session',
                          [('* ' if level == current else '  ') + level for level in levels])
        if index is not None:
            self._command('permissions', f'/permissions {levels[index]}')

    def _fetch_history(self, all_pages: bool = False) -> list:
        """The conversation's messages: the last page, or (``all_pages``) every page."""
        client = self.session.client
        cid = commands.current_conversation(self.session)
        if cid is None:
            return []
        if not all_pages:
            return list((client.history(cid) or {}).get('items') or [])
        items, offset = [], 0
        for _ in range(HISTORY_PAGES):
            page = client.history(cid, offset=offset) or {}
            got = list(page.get('items') or [])
            items += got
            offset += len(got)
            if not got or offset >= int(page.get('total') or 0):
                break
        return items

    def pick(self, title: str, labels) -> int | None:
        """``ReplContext.pick`` from a worker thread: open a ``PickerModal`` and wait for it.
        Blocks the worker, never the UI thread. None when cancelled or the app closes."""
        if self._quitting or not self.is_running:
            return None
        done = threading.Event()
        box = [None]

        def answered(value):
            box[0] = value
            done.set()

        def open_picker():
            if self.list_modal_open():
                done.set()  # Never stack pickers: this one counts as cancelled.
                return
            self.push_screen(PickerModal(title, list(labels)), callback=answered)

        if self._from_worker(open_picker) is None and not self.is_running:
            return None
        while not done.wait(0.1):
            if self._quitting or not self.is_running:
                return None
        return box[0]

    def list_modal_open(self) -> bool:
        return any(isinstance(screen, ListModal) for screen in self.screen_stack)

    async def _command_done(self, name, line, result, history=None) -> None:
        if result is None:  # Not a command after all: a message.
            await self.submit(line)
            return
        if name == 'help' and result.output:
            result.output = result.output.rstrip() + '\n\n' + TUI_HELP  # The app's own commands too.
        if history is not None:
            await self.show_conversation(history)
        if name in ('new', 'clear') and result.refresh:
            self.conversation_title = ''
            await self.show_home()
            if result.output:
                self.notify(result.output, timeout=3)
        elif result.output:
            await self.show_chat()
            self.chat.transcript.command_output(result.output)
        if result.refresh:
            if name in ('new', 'clear', 'resume'):
                self.changes_count = None  # Another conversation: recount below.
                self.changed_files = []
                self.cost_rounds.clear()
            self.refresh_state()
            self.refresh_changes()
        self.refresh_info()
        if result.exit:
            self.action_quit_app()
        elif result.send is not None:
            if self.runner.busy or self._sending:
                self.notify('Wait for the running turn to finish, then send the task again.', severity='warning')
            else:
                await self._send(result.send, mode='auto' if result.autonomous else None)

    def _lost_during_command(self) -> None:
        try:
            self.session.lost = True
        except AttributeError:
            pass
        self.notify('The engine went away while the command ran; run it again once reconnected.',
                    severity='warning')
        self.start_reconnect()

    # !command

    async def run_shell_line(self, cmd: str) -> None:
        if not cmd:
            self.notify('Usage: !<command>', severity='warning')
            return
        await self.show_chat()
        self.work(lambda: self._shell(cmd))

    def _shell(self, cmd: str) -> None:
        try:
            res = commands.run_shell(cmd, self.session.folder)
        except OSError as exc:
            self._from_worker(self.notify, f'Could not run the command: {exc}', severity='error')
            return
        self._from_worker(self._shell_done, cmd, res)

    def _shell_done(self, cmd: str, res) -> None:
        self._finder_cache.pop('files', None)  # A !command may have made or removed files.
        output = res.output.rstrip('\n')
        if self.chat is not None and self.chat.is_mounted:
            self.chat.transcript.shell_output(cmd, output, res.code)
            self.chat.transcript.status(f'(exit {res.code}) The output goes with your next message.')
        context = f'[Output of !{cmd} (exit {res.code})]\n{output}'
        if len(context) > SHELL_CONTEXT_LIMIT:
            context = context[:SHELL_CONTEXT_LIMIT] + '\n[… output truncated]'
        self.shell_context.append(context)

    # @ file finder

    def action_open_finder(self, prefix: str = '/') -> None:
        self.open_finder(prefix)

    def open_finder(self, prefix: str = '/') -> None:
        """Ctrl+P ('/') and Ctrl+L ('#'): start a finder search in the empty prompt."""
        prompt = next(iter(self.screen.query('#prompt')), None)
        if prompt is None:
            return
        if not prompt.text.strip():
            prompt.load_text(prefix)
            prompt.move_cursor(prompt.document.end)
        prompt.focus()
        prompt.sync_hints()

    def finder_source(self, kind: str) -> tuple:
        """(rows, still loading) for the finder: the folder's files or its conversations, each
        loaded once in the background (a scan never blocks typing)."""
        cache = self._finder_cache
        if kind not in cache:
            cache[kind] = None
            loader = self._scan_files if kind == 'files' else self._list_conversations
            self.in_thread(loader, 'finder-' + kind)
        rows = cache[kind]
        return (rows or []), rows is None

    def _scan_files(self) -> None:
        try:
            rows = pickers.list_files(str(self.session.folder))
        except Exception:
            rows = []
        self._from_worker(self._finder_loaded, 'files', rows)

    def _list_conversations(self) -> None:
        try:
            listing = getattr(self.session.client, 'conversations', None)
            rows = listing(self.session.folder) or [] if listing is not None else []
        except Exception:
            rows = []
        self._from_worker(self._finder_loaded, 'conversations', rows)

    def _finder_loaded(self, kind: str, rows) -> None:
        self._finder_cache[kind] = list(rows)
        for sheet in self.screen.query('#finder'):
            sheet.refresh_results()

    def changed_paths(self) -> frozenset:
        return frozenset(path for _state, path, _a, _r in self.changed_files)

    def action_files(self) -> None:
        """The palette's Files entry: type '@' (with a space before it when needed)."""
        prompt = next(iter(self.screen.query('#prompt')), None)
        if prompt is None:
            return
        row, column = prompt.cursor_location
        line = prompt.document.get_line(row)
        if line[:column].endswith('@'):
            prompt.focus()
            return
        prompt.insert('@' if column == 0 or line[column - 1:column].isspace() else ' @')
        prompt.focus()

    # --- turns ---------------------------------------------------------------

    async def submit(self, text: str) -> None:
        """Send ``text`` as a message (after the running turn and the messages queued before it)."""
        if not str(text or '').strip():
            return
        if self.runner.busy or self.queued or self._sending or self._reconnecting:
            self.queue(text)
            return
        if getattr(self.session, 'lost', False) and self.connect is not None:
            self.queue(text)  # Sent once reconnected.
            self.start_reconnect()
            return
        await self._send(text)

    def queue(self, text: str, *, first: bool = False) -> None:
        if first:
            self.queued.insert(0, text)
        else:
            self.queued.append(text)
        self._unnoted.append(text)  # Queued on the way to the chat screen: noted once it is up.
        self._note_queued()
        if getattr(self.session, 'lost', False) and self.connect is not None:
            self.start_reconnect()  # After a failed reconnect, anything new tries again.

    def _note_queued(self) -> None:
        if self.chat is None or not self.chat.is_mounted or not self.chat.is_attached:
            return
        for text in self._unnoted:
            self.chat.transcript.status(queued_note(text))
        self._unnoted.clear()

    async def _send(self, text: str, *, from_queue: bool = False, mode: str | None = None) -> bool:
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
        if self.shell_context:  # !command outputs go with this message.
            body = '\n\n'.join(self.shell_context) + ('\n\n' + body if body else '')
            self.shell_context.clear()
        self.chat.begin_turn(text)
        self.cost_turn += 1
        self._note_queued()
        deep, self.deep_next = self.deep_next, False
        self.runner.start(body, attachments=attachments, mode=mode or self.mode, deep=deep)
        self._set_title("working")
        return True

    async def _drain_queue(self) -> None:
        """Run what waited: messages start a turn (and stop the draining); commands, !shell
        and actions run one at a time (their end drains again)."""
        while (self.queued and not self.runner.busy and not self._sending and not self._reconnecting
               and not self._inflight and not self._quitting):
            item = self.queued.pop(0)
            if isinstance(item, QueuedAction):
                item.run()
                continue
            name, _arg = split_command(item)
            if item.startswith('!') or (name is not None and name not in commands.PASSTHROUGH):
                await self.handle_line(item, from_queue=True)
                continue
            if await self._send(item, from_queue=True):
                break

    async def show_chat(self) -> None:
        if self.chat is None or not self.chat.is_attached:
            self.chat = ChatScreen()
        if self.screen is not self.chat:
            await self.switch_screen(self.chat)

    def forget_plan(self) -> None:
        self.plan_steps = []

    def drop_local_card(self) -> None:
        """Leaving the conversation: a waiting plan card stands down (no message is sent)."""
        card, self._local_card = self._local_card, None
        if card is not None and not card.done:
            card.on_answer = None
            card.answer('keep')

    async def show_home(self) -> None:
        self.drop_local_card()
        self.forget_plan()
        self.chat = None
        if not isinstance(self.screen, HomeScreen):
            await self.switch_screen(HomeScreen(prompt=''))

    async def show_conversation(self, items) -> None:
        """A fresh chat screen with an opened conversation's saved messages."""
        self.drop_local_card()
        self.forget_plan()
        self.chat = ChatScreen()
        await self.switch_screen(self.chat)
        transcript = self.chat.transcript
        for item in items or []:
            role = item.get('role') if isinstance(item, dict) else None
            content = str(item.get('content') or '').strip() if role else ''
            if not content:
                continue
            if role == 'user':
                transcript.add_user(content)
            elif role == 'assistant':
                transcript.add_answer(content)
        self.last_answer = next((str(i.get('content') or '') for i in reversed(items or [])
                                 if isinstance(i, dict) and i.get('role') == 'assistant'), self.last_answer)

    def on_turn_event(self, message: TurnEvent) -> None:
        event = message.event
        if self.chat is not None:
            self.chat.turn_event(event)
        kind = event.get('kind')
        data = event.get('data') if isinstance(event.get('data'), dict) else {}
        if kind == 'text' and data.get('kind') == 'context':
            for key, name in (('ctx_used', 'used'), ('ctx_max', 'maximum'), ('rate', 'rate')):
                if data.get(name) is not None:
                    self.cmd_state[key] = data[name]
            self.refresh_info()
        elif kind == 'text' and data.get('kind') == 'round':
            index = 1 + sum(1 for r in self.cost_rounds if r['turn'] == self.cost_turn)
            self.cost_rounds.append(cost.from_event(data, self.cost_turn, index))
            self.refresh_info()
        elif kind in ('progress', 'tool', 'model'):
            self.refresh_info()

    def apply_idle_events(self) -> None:
        """Between turns (after each one, and on a timer), pick up what the host sent meanwhile:
        a model switched or unloaded elsewhere updates the mode line and side panel, with a
        toast. Never while a turn runs or starts: those events belong to ``run_turn``. Runs on
        the UI thread, which also starts turns, so the check cannot race a start; reading the
        Session's buffered events never waits on the host."""
        if self.runner.busy or self._sending or self._quitting:
            return
        take = getattr(self.session, 'take_idle_events', None)
        try:
            events = take() if take is not None else []
        except Exception:
            return
        changed = False
        for event in events or []:
            if not isinstance(event, dict) or event.get('kind') != 'model':
                continue
            data = event.get('data') if isinstance(event.get('data'), dict) else {}
            if data.get('switched'):
                label = dict(BACKENDS).get(data.get('backend'))
                if label and label != self.backend_name and data.get('backend') != self._own_switch:
                    self.backend_name = label
                    self.notify(f'Backend switched to {label}.', timeout=4)
            elif data.get('unloaded'):
                self.model_name = 'no model'
                self.notify('The model was unloaded.', timeout=4)
            else:
                self.model_name = commands.model_label(data.get('path'))
                self.notify(f'Model switched to {self.model_name}.', timeout=4)
            changed = True
        if changed:
            self.refresh_state()  # Backend and context size may have changed too.
            self.refresh_info()

    # --- approvals and menus ---------------------------------------------------

    async def on_confirm_request(self, message: ConfirmRequest) -> None:
        await self.show_request(ApprovalCard(message.data), message.reply)

    async def on_menu_request(self, message: MenuRequest) -> None:
        card = MenuCard(message.data, on_custom=self.await_custom_answer)
        if card.empty:
            message.reply(None)
            return
        await self.show_request(card, message.reply)

    async def show_request(self, card: Card, reply) -> None:
        """Put ``card`` in the conversation (open dialogs and the palette are dismissed first,
        with their 'nothing chosen' result); its answer goes to ``reply``, once."""
        if card.request_id is not None and card.request_id in self._expired:
            self._expired.discard(card.request_id)  # Closed by the host before it got here.
            reply(card.default)
            return
        from App.tui.chat import LONG_TURN_SECONDS
        running = self.chat.turn_seconds() if self.chat is not None else None
        self._set_title('needs you')
        self._attention('Verna needs you', 'An approval or a choice is waiting (it expires in 5 minutes).',
                        desktop=running is not None and running >= LONG_TURN_SECONDS)
        while isinstance(self.screen, ModalScreen):
            self.screen.dismiss(None)  # A picker waiting on its result gets None, never hangs.
        if self._request is not None and not self._request[0].done:
            # One card at a time: the keys answer the open one, so a second request waits its
            # turn instead of replacing it (the first would never get its answer).
            self._waiting.append((card, reply))
            return
        if self.chat is None or self.screen is not self.chat:
            await self.show_chat()

        def answered(answer, card=card):
            if self._request is not None and self._request[0] is card:
                self._request = None
            reply(answer)
            self.after_card(card, answer)
            self._show_next_request()

        card.on_answer = answered
        self._request = (card, reply)
        self.chat.transcript.add_card(card)
        self.chat.show_hints()

    def show_plan_card(self, steps) -> None:
        """A finished plan-mode turn: go ahead in auto, or keep planning."""
        chat = self.chat
        if chat is None or not chat.is_mounted:
            return
        card = PlanCard(steps)

        def answered(answer, card=card):
            if self._local_card is card:
                self._local_card = None
            self.after_card(card, answer)
            if answer == 'go':
                self.mode = 'auto'
                self.call_later(self.handle_line, PlanCard.GO_TEXT)

        card.on_answer = answered
        self._local_card = card
        chat.transcript.add_card(card)
        chat.show_hints()

    def active_card(self):
        """The newest card still waiting for an answer, if any."""
        if self._request is not None and not self._request[0].done:
            return self._request[0]
        card = self._local_card
        if card is None or card.done or not card.is_attached or card.screen is not self.screen:
            return None
        return card

    def empty_prompt_key(self, key: str) -> bool:
        """A key pressed in the empty prompt: the waiting card's keys answer it; with Glance
        open, d / u open the changes / undo views (True = used)."""
        card = self.active_card()
        if card is not None and card.answer_key(key):
            return True
        if isinstance(self.screen, HomeScreen):
            conversation = self.screen.resume_key(key)
            if conversation is not None:
                self.call_later(self.handle_line, f'/resume {conversation}')
                return True
        if self.glance_open() and key in ('d', 'u'):
            self.action_changes() if key == 'd' else self.action_undo()
            return True
        return False

    def await_custom_answer(self, card) -> None:
        """A menu's 'type your own answer…': the next submitted line answers ``card``."""
        self._custom_for = card
        prompt = next(iter(self.screen.query('#prompt')), None)
        if prompt is not None:
            prompt.placeholder = 'your answer…'
            prompt.focus()

    def after_card(self, card, answer) -> None:
        """Back to the prompt once a card is answered (its text kept); a denial invites a reason."""
        if self._custom_for is card:
            self._custom_for = None
        chat = self.chat
        if chat is None or not chat.is_mounted:
            return
        prompt = next(iter(chat.query('#prompt')), None)
        if prompt is not None:
            from App.tui.chat import PLACEHOLDER
            deny = isinstance(card, ApprovalCard) and answer == 'no' and not card.expired
            prompt.placeholder = 'say why (optional)…' if deny else PLACEHOLDER
            if self.screen is chat:
                prompt.focus()
        chat.show_hints()

    def _show_next_request(self) -> None:
        """After a card is answered, open the next request that waited behind it."""
        if self._waiting and (self._request is None or self._request[0].done) and not self._quitting:
            card, reply = self._waiting.pop(0)
            self.call_later(self.show_request, card, reply)

    def _answer_waiting(self) -> None:
        """Answer every request still queued behind the open card with its default."""
        waiting, self._waiting = self._waiting, []
        for card, reply in waiting:
            reply(card.default)

    def close_request(self) -> None:
        """Deny / cancel the waiting approval or menu, if any, and those queued behind it."""
        self._answer_waiting()
        if self._request is not None:
            card, _reply = self._request
            self._request = None
            card.answer_default()

    def _on_expired(self, request_id) -> None:
        self.post_message(RequestExpired(request_id))

    def on_request_expired(self, message: RequestExpired) -> None:
        queued = next((item for item in self._waiting if item[0].request_id == message.request_id), None)
        if queued is not None:  # Closed by the host while it waited behind another card.
            self._waiting.remove(queued)
            queued[1](queued[0].default)
            self.notify(approvals.EXPIRED_TEXT, severity='warning', timeout=4)
            return
        if self._request is not None and self._request[0].request_id == message.request_id:
            card = self._request[0]
            self._request = None
            card.expire()  # The card says 'expired'; no extra note.
        else:
            if message.request_id is not None:
                self._expired.add(message.request_id)
            if self.chat is not None and self.chat.is_mounted:
                self.chat.transcript.status(approvals.EXPIRED_TEXT, 'warning')
        self.notify(approvals.EXPIRED_TEXT, severity='warning', timeout=4)

    # --- attention: bell, desktop notification, terminal title ---------------------

    def _set_title(self, state: str) -> None:
        """The terminal window/tab title, so a glance at the taskbar says what Verna is doing."""
        if not load_settings().get('attention', True):
            return
        driver = getattr(self, '_driver', None)
        try:
            if driver is not None:
                driver.write(f'\x1b]0;Verna · {state}\x07')
        except Exception:  # A terminal without titles must never break the chat.
            pass

    def _attention(self, title: str, body: str, *, desktop: bool) -> None:
        """Nothing used to signal that a long run ended or an approval was waiting (approvals
        expire after 5 minutes unseen). Bell always; a desktop notification for long runs.
        Off with "attention": false in cli-tui.json."""
        if not load_settings().get('attention', True):
            return
        try:
            self.bell()
        except Exception:
            pass
        if desktop:
            def send():
                try:
                    from tools import desktop_os
                    desktop_os.notify({'title': title, 'texto': body, 'hint': ''})
                except Exception:
                    pass
            threading.Thread(target=send, name='verna-tui-notify', daemon=True).start()

    def _turn_attention(self, result) -> None:
        from App.tui.chat import LONG_TURN_SECONDS
        from App.tui.cost import duration
        chat = self.chat
        started = getattr(chat, '_turn_started', None) if chat is not None else None
        seconds = time.monotonic() - started if started is not None else 0
        self._set_title({'completed': 'done', 'incomplete': 'stopped early', 'error': 'failed'}.get(
            result.status, 'interrupted'))
        if seconds < LONG_TURN_SECONDS:
            return
        what = {'completed': 'finished', 'incomplete': 'stopped before finishing', 'error': 'failed'}.get(
            result.status, 'was interrupted')
        changed = f' · {self.changes_count} files changed' if getattr(self, 'changes_count', 0) else ''
        self._attention(f'Verna {what}', f'{self.conversation_title or "Task"} · {duration(seconds)}{changed}',
                        desktop=True)

    async def on_turn_finished(self, message: TurnFinished) -> None:
        self.turns_finished += 1
        self._finder_cache.pop('files', None)  # The turn may have made or removed files.
        result = message.result
        try:
            self.close_request()  # Cancelled with a dialog open: its answer was already 'no' / None.
            self._expired.clear()
            if result.text and result.status in ('completed', 'incomplete'):
                self.last_answer = result.text
            if self.chat is not None:
                self.chat.turn_finished(result)
        finally:
            self.runner.finish()  # Only now may the next turn start (see TurnRunner).
        self.apply_idle_events()
        self.refresh_state()
        self.refresh_changes()
        self._turn_attention(result)
        if getattr(self.session, 'lost', False) and self.connect is not None:
            self.start_reconnect()
            return
        await self._drain_queue()

    # --- reconnect -------------------------------------------------------------

    def _on_lost(self) -> None:
        self.post_message(EngineLost())

    def on_engine_lost(self, message: EngineLost) -> None:
        if self.runner.busy:
            return  # The turn ends (interrupted) first; on_turn_finished reconnects.
        self.start_reconnect()

    def start_reconnect(self) -> None:
        if self._reconnecting or self._quitting or self.runner.busy:
            return  # Busy: the turn ends (interrupted) first and on_turn_finished reconnects.
        if self.connect is None:
            self.notify('Lost the connection to the Verna engine.', severity='error')
            return
        self._reconnecting = True
        self.notify(LOST_TEXT, severity='warning')
        self.in_thread(self._reconnect, 'reconnect')

    def _reconnect(self) -> None:
        def waiting():
            self._from_worker(self.notify, WAIT_TEXT, severity='warning', timeout=10)

        try:
            new = shared_reconnect.reconnect(self.session, self.options, connect=self.connect,
                                             session_factory=self.session_factory, on_wait=waiting)
        except Exception as exc:
            self._from_worker(self._reconnect_failed, exc)
            return
        if self._quitting or not self.is_running:
            self._discard(new)  # Quit while reconnecting: nobody else will close it.
            return
        self._from_worker(self._reconnected, new)

    @staticmethod
    def _discard(session) -> None:
        for close in (getattr(session, 'close', None), getattr(getattr(session, 'connection', None), 'close', None)):
            try:
                close and close()
            except Exception:
                pass

    async def _reconnected(self, new) -> None:
        if self._quitting:
            self._discard(new)
            self._reconnecting = False
            return
        self.created.append(new)
        self._hook(new)
        self.session = new
        self.runner.session = new
        self.ctx.session = new
        self._reconnecting = False
        self.refresh_state()
        self.refresh_changes()
        self.notify(f'Reconnected (engine: {commands.owner_label(new.connection)}).', timeout=4)
        if self.chat is not None and self.chat.is_mounted:  # A lasting record for the morning, not just a toast.
            self.chat.transcript.status(time.strftime('%H:%M') + ' Lost the engine and reconnected.')
        if self._quitting:
            return
        await self._drain_queue()

    def _reconnect_failed(self, exc) -> None:
        self._reconnecting = False
        self.notify(f'Could not reconnect: {exc}', severity='error', timeout=8)
        if self.queued:
            count = len(self.queued)
            note = (f"{count} queued item{'s' if count != 1 else ''} wait{'' if count != 1 else 's'} for the next "
                    'successful reconnect; send a message to try again.')
            if self.chat is not None and self.chat.is_mounted:
                self.chat.transcript.status(note, 'warning')
            self.notify(note, severity='warning', timeout=8)

    # --- power tools -------------------------------------------------------------

    def action_model(self) -> None:
        self.run_command_line('/model')

    def action_sessions(self, from_queue: bool = False) -> None:
        """Ctrl+L, /sessions: the finder on this folder's conversations (listed fresh)."""
        self._finder_cache.pop('conversations', None)
        self.open_finder('#')

    def action_skills(self, from_queue: bool = False) -> None:
        if not from_queue and self.must_wait():
            self.queue(QueuedAction('Skills', lambda: self.action_skills(from_queue=True)))
            return
        if self.list_modal_open():
            return
        self._inflight += 1
        self.in_thread(self._load_skills, 'skills')

    def _load_skills(self) -> None:
        try:
            data = self.session.client.skills() or {}
        except HostLost:
            self._from_worker(self._lost_during_command)
            self._from_worker(self._end_work)
            return
        except Exception as exc:
            self._from_worker(self.notify, f'Could not list the skills: {exc}', severity='error')
            self._from_worker(self._end_work)
            return
        catalog = (data.get('catalog') or {}).get('skills') or []
        active = [str(s.get('name')) if isinstance(s, dict) else str(s) for s in data.get('active') or []]
        self._from_worker(self._open_skills, catalog, active)

    def _open_skills(self, catalog, active) -> None:
        if not catalog:
            self.notify('No skills installed.')
            self._end_work()
            return

        def chosen(name):
            if name:
                turn_on = name not in active
                self.work(lambda: self._toggle_skill(name, turn_on))
            self._end_work()

        self.push_screen(SkillsModal(catalog, active), callback=chosen)

    def _toggle_skill(self, name: str, active: bool) -> None:
        try:
            result = self.session.client.set_skill(name, active) or {}
        except HostLost:
            self._from_worker(self._lost_during_command)
            return
        except Exception as exc:
            self._from_worker(self.notify, f'Could not change the skill: {exc}', severity='error')
            return
        if result.get('ok') is False:
            self._from_worker(self.notify, str(result.get('error') or 'Could not change the skill.'),
                                  severity='warning')
            return
        self._from_worker(self.notify, f"Skill {name} {'on' if active else 'off'}.", timeout=3)
        self._from_worker(self.refresh_state)

    # --- inference backend ------------------------------------------------------------

    def action_backend(self, arg: str = '', from_queue: bool = False) -> None:
        """/backend and the palette's Backend: pick llama.cpp or Strata (then a Strata preset)
        and switch. It waits for the running turn, like the other session-changing commands."""
        if not from_queue and self.must_wait():
            self.queue(QueuedAction('Backend', lambda: self.action_backend(arg, from_queue=True)))
            return
        wanted = None
        if arg:
            wanted = BACKEND_ALIASES.get(arg.strip().lower())
            if wanted is None:
                self.notify(f'Unknown backend {arg}. Choose: llamacpp, strata.', severity='warning')
                return
        elif self.list_modal_open():
            return
        self.work(lambda: self._switch_backend(wanted))

    def _switch_backend(self, wanted: str | None) -> None:
        """Command worker: the pickers block this thread, never the UI."""
        from App.cli.client import HostError
        client = self.session.client
        try:
            state = client.backend() or {}
            strata = state.get('strata') if isinstance(state.get('strata'), dict) else {}
            backend = wanted
            if backend is None:
                current = state.get('backend')
                index = self.pick('Inference backend',
                                  [('* ' if key == current else '  ') + label for key, label in BACKENDS])
                if index is None:
                    return
                backend = BACKENDS[index][0]
            preset = None
            if backend == 'strata':
                listing = client.backend_presets() or {}
                names = [str(p['name']) for p in listing.get('presets') or [] if isinstance(p, dict) and p.get('name')]
                if not names:
                    self._from_worker(self.notify, str(listing.get('error') or NO_PRESETS), severity='error')
                    return
                saved = strata.get('preset')
                details = {str(p['name']): p for p in listing['presets'] if isinstance(p, dict) and p.get('name')}
                labels = []
                for name in names:
                    model = details[name].get('model')
                    labels.append(('* ' if name == saved else '  ') + name + (f'  ({model})' if model else ''))
                index = self.pick('Strata preset', labels)
                if index is None:
                    return
                preset = names[index]
            self._from_worker(self.notify, f'Switching to {dict(BACKENDS)[backend]}…', timeout=4)
            self._own_switch = backend
            try:
                client.set_backend(backend, preset)
            except Exception:
                self._own_switch = None
                raise
        except HostLost:
            self._from_worker(self._lost_during_command)
            return
        except HostError as exc:  # The host's refusals are English.
            self._from_worker(self.notify, str(exc), severity='error')
            return
        except Exception as exc:
            self._from_worker(self.notify, f'Could not switch the backend: {exc}', severity='error')
            return
        self._from_worker(self._backend_switched, backend)

    def _backend_switched(self, backend: str) -> None:
        self._own_switch = None
        self.notify(f'Backend switched to {dict(BACKENDS)[backend]}.', timeout=4)
        self.backend_name = dict(BACKENDS)[backend]
        self.refresh_state()  # The model and context follow the backend.
        self.refresh_info()

    # --- changes and undo ----------------------------------------------------------

    def refresh_changes(self) -> None:
        """Recount the files changed in this conversation (side panel), off the UI thread."""
        self._changes_gen += 1
        generation = self._changes_gen
        self.in_thread(lambda: self._count_changes(generation), 'changes-count')

    def _count_changes(self, generation: int) -> None:
        try:
            data = self.session.client.changes(diffs=False)
            count = count_files(data)
            rows = changed_rows(data)
        except HostLost:
            self._from_worker(self._lost_during_command)
            return
        except Exception:  # Best effort: the panel keeps what it had.
            return
        self._from_worker(self._set_changes_count, count, generation, rows)

    def _set_changes_count(self, count: int, generation: int | None = None, rows=None) -> None:
        if generation is not None and generation != self._changes_gen:
            return  # A newer count was requested (or fresher data arrived).
        self.changes_count = count
        if rows is not None:
            known = {path: (added, removed) for _state, path, added, removed in self.changed_files}
            self.changed_files = [(state, path, *known.get(path, (None, None))) for state, path, _a, _r in rows]
        self.refresh_info()

    def action_changes(self) -> None:
        self.in_thread(lambda: self._load_changes(False), 'changes')

    def action_undo(self, from_queue: bool = False) -> None:
        """Undo changes files: it waits for the running turn (as /undo does), and what is
        queued after it waits until the undo screen is closed."""
        if not from_queue and self.must_wait():
            self.queue(QueuedAction('Undo', lambda: self.action_undo(from_queue=True)))
            return
        self._inflight += 1  # Ends when the undo screen closes (or there is nothing to undo).
        self.in_thread(lambda: self._load_changes(True), 'changes')

    def _load_changes(self, undo: bool) -> None:
        try:
            data = self.session.client.changes() or {}
        except HostLost:
            self._from_worker(self._lost_during_command)
            if undo:
                self._from_worker(self._end_work)
            return
        except Exception as exc:
            self._from_worker(self.notify, f'Could not list the changes: {exc}', severity='error')
            if undo:
                self._from_worker(self._end_work)
            return
        self._from_worker(self._open_changes, data, undo)

    def _open_changes(self, data: dict, undo: bool) -> None:
        self._changes_gen += 1
        self._set_changes_count(count_files(data))
        if not changed_tasks(data):
            self.notify('Nothing to undo.' if undo else 'No files changed in this conversation.', timeout=3)
            if undo:
                self._end_work()
            return
        if undo:
            def closed(_results):
                self.refresh_changes()
                self._end_work()

            self.push_screen(UndoModal(data, self.session.client.undo), callback=closed)
        else:
            self.push_screen(ChangesModal(data))

    def action_theme(self) -> None:
        if self.list_modal_open():
            return
        names = list(THEMES)

        def chosen(index):
            if index is not None:
                self.set_theme(names[index])

        self.push_screen(PickerModal('Theme', [THEME_LABELS[n] for n in names],
                                     current=names.index(self.theme) if self.theme in names else None),
                         callback=chosen)

    def set_theme(self, name: str) -> None:
        self.theme = name
        save_settings(theme=name)
        self.notify(f'Theme: {THEME_LABELS.get(name, name)}.', timeout=2)

    def action_toggle_deep(self) -> None:
        self.deep_next = not self.deep_next
        self.notify('Deep research is on for the next message.' if self.deep_next else 'Deep research is off.',
                    timeout=3)

    def action_copy(self) -> None:
        text = self.last_answer
        if not text.strip():
            self.notify('No answer to copy yet.', severity='warning')
            return
        self.in_thread(lambda: self._copy(text), 'copy')

    def _copy(self, text: str) -> None:
        import pyperclip
        try:
            pyperclip.copy(text)
        except Exception as exc:
            self._from_worker(self.notify, f'Could not copy: {exc}', severity='error')
            return
        self._from_worker(self.notify, 'Copied the last answer.', timeout=2)

    def action_export(self) -> None:
        self.in_thread(self._export, 'export')

    def _export(self) -> None:
        session = self.session
        cid = commands.current_conversation(session)
        if cid is None:
            self._from_worker(self.notify, 'Nothing to export yet.', severity='warning')
            return
        try:
            items = self._fetch_history(all_pages=True)
            name = f"verna-{cid}-{time.strftime('%Y%m%d-%H%M')}.md"
            path = Path(str(session.folder)) / name
            path.write_text(export_markdown(self.conversation_title or f'Conversation {cid}', session.folder, items),
                            encoding='utf-8')
        except HostLost:
            self._from_worker(self._lost_during_command)
            return
        except Exception as exc:
            self._from_worker(self.notify, f'Could not export: {exc}', severity='error')
            return
        self._from_worker(self._command_done, 'export', '/export', commands.CommandResult(f'Exported to {path}'))

    # --- actions -----------------------------------------------------------

    def check_action(self, action: str, parameters) -> bool | None:
        if action in self.MODAL_BLOCKED and isinstance(self.screen, ModalScreen):
            return False  # Tab moves focus inside dialogs; the others wait until it closes.
        return True

    def action_cycle_mode(self) -> None:
        """Tab: completes the command being typed; on an empty box it cycles the turn mode."""
        prompt = next(iter(self.screen.query('#prompt')), None)
        card = self.active_card()
        if card is not None and prompt is not None and prompt.text.strip():
            card.focus()  # Typing a message while a card waits: Tab, then the card's key.
            return
        if prompt is not None and prompt.autofill():
            return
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
        card = self.active_card()
        if card is not None and not isinstance(screen, ModalScreen):
            card.answer_default()
            return
        if isinstance(screen, ModalScreen):
            screen.dismiss(None)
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

    async def action_quit(self) -> None:
        """Textual's Ctrl+Q: the same as Ctrl+D (cancel, deny, close)."""
        self.action_quit_app()

    def _quit_warning(self):
        """What quitting now would stop, or None. A long turn in this terminal, or (when this
        terminal runs the engine) the turns of other terminals, which quitting also ends."""
        from App.tui.chat import LONG_TURN_SECONDS
        from App.tui.cost import duration
        chat = self.chat
        running = chat.turn_seconds() if chat is not None else None
        if running is not None and running >= LONG_TURN_SECONDS:
            return f'the task running here ({duration(running)})'
        connection = getattr(self.session, 'connection', None)
        if getattr(connection, 'owned', None):
            try:
                others = int(connection.client.health().get('clients') or 0) - 1
            except Exception:
                others = 0
            if others > 0:
                return (f"the engine this terminal runs, used by {others} other terminal"
                        f"{'s' if others != 1 else ''}")
        return None

    def action_quit_app(self, return_code: int = 0) -> None:
        """Leave. A waiting approval is answered 'no' (menus: cancelled) and a running turn is
        cancelled; ``run_tui`` / ``verna_cli`` then close the Sessions and connections. Quitting
        over a long task or an engine other terminals use needs a second press."""
        from App.tui.chat import CONFIRM_PRESS_SECONDS
        if return_code == 0 and not self._quitting:
            now = clock()
            armed = getattr(self, '_quit_armed', 0.0)
            if not armed or now - armed > CONFIRM_PRESS_SECONDS:
                warning = self._quit_warning()
                if warning:
                    self._quit_armed = now
                    self.notify(f'Quitting stops {warning}. Press again to quit.', timeout=CONFIRM_PRESS_SECONDS)
                    return
        self._quitting = True  # Pickers waiting in command workers return None.
        self._answer_waiting()
        if self._request is not None:
            modal, reply = self._request
            self._request = None
            reply(modal.default)
        if self.runner.busy:  # Cancelling talks to the host: never on the UI thread.
            threading.Thread(target=self.runner.cancel, name='verna-tui-cancel', daemon=True).start()
        self.exit(return_code=return_code)

    def action_restart(self) -> None:
        """Leave with ``RESTART_EXIT_CODE``: ``verna_cli`` relaunches this process, so code edited
        in Verna's own source is read again (native TUI changes need that)."""
        self.action_quit_app(RESTART_EXIT_CODE)
