"""Interactive terminal session for `verna` (an inline REPL, Claude Code style).

The prompt runs on the main thread. A turn runs on a worker thread while the prompt
stays live (our console prints above it through a StdoutProxy) so Esc/Ctrl+C
interrupt and the user can type ahead. Approvals and menus asked by the worker are handed to the main thread: the
live prompt is closed with a WAKE result, the question runs as its own inline
prompt, and the live prompt comes back with the draft the user had typed.
"""
import concurrent.futures
import contextlib
import dataclasses
import hashlib
import os
import re
import sys
import threading
import time
from pathlib import Path

from prompt_toolkit import PromptSession
from prompt_toolkit.application import create_app_session
from prompt_toolkit.completion import Completer, Completion, PathCompleter
from prompt_toolkit.document import Document
from prompt_toolkit.history import FileHistory
from prompt_toolkit.output import create_output
from prompt_toolkit.patch_stdout import StdoutProxy

from App.cli import approvals, bootstrap, commands, keys
from App.cli.client import HostLost
from App.cli.render import Renderer, parse_args, tool_ok, tool_summary
from App.cli.session_types import TurnResult
from tools.toolkit_support import DATA_DIR

SHELL_CONTEXT_LIMIT = 20000
ESCAPE_DELAY = 0.05
PROMPT = '> '


class _Signal:
    def __init__(self, name):
        self.name = name

    def __repr__(self):
        return f'<{self.name}>'


WAKE = _Signal('wake')   # The live prompt was closed so the main thread can do work.
EXIT = _Signal('exit')   # Ctrl+D / Ctrl+C twice.
EOF = _Signal('eof')     # Input closed.


# --- pieces (tested directly) ------------------------------------------------------

def history_path(folder: str) -> Path:
    digest = hashlib.sha1(os.path.normcase(folder).encode('utf-8')).hexdigest()
    return DATA_DIR / 'cli-history' / f'{digest}.txt'


def banner(session, model: str) -> str:
    return f'Verna · {model} · {session.folder} · engine: {commands.owner_label(session.connection)}'


def build_prompt_session(*, input, output, history, completer, key_bindings, toolbar) -> PromptSession:
    ps = PromptSession(input=input, output=output, history=history, completer=completer,
                       key_bindings=key_bindings, bottom_toolbar=toolbar, multiline=True,
                       prompt_continuation=lambda width, line, soft: ' ' * width,
                       complete_while_typing=False, reserve_space_for_menu=4)
    # Esc must interrupt at once; Alt+Enter still works because the console reports
    # Alt as Escape+key in the same read.
    ps.app.ttimeoutlen = ESCAPE_DELAY
    ps.app.timeoutlen = ESCAPE_DELAY
    return ps


class VernaCompleter(Completer):
    """Slash commands; skill names after `/skill `; skill/tool names and paths after `@`;
    paths for words that look like paths."""

    def __init__(self, folder, names):
        self.folder = folder
        self.names = names  # () -> {'skills': [...], 'tools': [...]}
        self._paths = PathCompleter(get_paths=lambda: [self.folder], expanduser=True)

    def _path_completions(self, fragment, event):
        yield from self._paths.get_completions(Document(fragment, len(fragment)), event)

    def get_completions(self, document, complete_event):
        text = document.text_before_cursor
        if text.startswith('/') and not any(c.isspace() for c in text):
            for name in commands.NAMES:
                if ('/' + name).startswith(text.lower()):
                    yield Completion('/' + name, start_position=-len(text))
            return
        names = self.names() or {}
        m = re.match(r'^/skill\s+(?:off\s+)?(\S*)$', text)
        if m:
            fragment = m.group(1)
            for skill in names.get('skills') or []:
                if skill.startswith(fragment):
                    yield Completion(skill, start_position=-len(fragment))
            return
        word = re.search(r'(\S*)$', text).group(1)
        if word.startswith('@'):
            fragment = word[1:]
            if not any(c in fragment for c in '/\\'):
                for kind in ('skills', 'tools'):
                    for name in names.get(kind) or []:
                        if name.startswith(fragment):
                            yield Completion('@' + name, start_position=-len(word), display_meta=kind[:-1])
            yield from self._path_completions(fragment, complete_event)
        elif any(c in word for c in '/\\') or word.startswith('.'):
            yield from self._path_completions(word, complete_event)


def _enable_vt():
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    except Exception:
        pass


def _make_console(file=None):
    from rich.console import Console
    _enable_vt()
    return Console(file=file, highlight=False, legacy_windows=False)


def _default_session_factory(connection, folder, options):
    from App.cli.session import Session
    return Session(connection, folder, options)


def _set(obj, name, value):
    try:
        setattr(obj, name, value)
    except AttributeError:
        pass


# --- the REPL ----------------------------------------------------------------------

class Repl:
    def __init__(self, session, options, *, input=None, output=None, console=None, history=None,
                 connect=bootstrap.connect, session_factory=None, stdout=None):
        self.session = session
        self.options = options
        self.input, self.output = input, output
        # Our own console writes above the live prompt during a turn (see _above_prompt).
        # sys.stdout is never patched: an engine owned by this process prints there (a log).
        self._own_console = console is None
        self.console = console or _make_console(stdout)
        self.renderer = Renderer(self.console)
        self.connect = connect
        self.session_factory = session_factory or _default_session_factory
        self.state = {}                      # model, effort_default, ctx_used, ctx_max, rate, queue, skills
        self.names = {'skills': [], 'tools': []}
        self.ctx = commands.ReplContext(session=session, state=self.state, pick=self.pick,
                                        say=lambda text: self.say(text, 'dim'))
        self.shell_context = []
        self.queued = []
        self.draft = ''
        self.lock = threading.Lock()
        self.requests = []                   # (fn, data, future) from the turn thread
        self.turn_done = threading.Event()
        self.turn_done.set()
        self.result = None
        self.interrupts = 0                  # Esc/Ctrl+C presses during the running turn.
        self.exit_requested = False
        self.exit_now = False
        self.lost = False
        self.text_buf = ''
        self.thought_buf = ''
        self.tool_started = {}
        self.created_connections = []
        self.created_sessions = []
        self.expired = set()                 # Approval/menu ids the host closed before they were answered.
        self.task_status = None              # 'queued' / 'waiting' while the turn's task waits.
        self.exit_code = 0
        self._hook(session)
        if history is None:
            path = history_path(session.folder)
            path.parent.mkdir(parents=True, exist_ok=True)
            history = FileHistory(str(path))
        self.ps = build_prompt_session(
            input=input, output=output, history=history,
            completer=VernaCompleter(session.folder, lambda: self.names),
            key_bindings=keys.bindings(is_busy=self.busy, on_interrupt=self.interrupt, on_exit=self.request_exit,
                                       on_toggle_thinking=self.toggle_thinking, on_expand_tool=self.expand_tool),
            toolbar=self.toolbar)

    # --- printing ---------------------------------------------------------------

    def say(self, text, style=None):
        self.console.print(str(text), style=style, markup=False, highlight=False, soft_wrap=True)

    # --- status -----------------------------------------------------------------

    def busy(self):
        return not self.turn_done.is_set()

    def toolbar(self):
        self.apply_idle_events()
        state = dict(self.state)
        state['effort'] = getattr(self.session, 'effort', None) or self.state.get('effort_default')
        state['permission'] = getattr(self.session, 'permission', None)
        line = self.renderer.status_line(state)
        if self.state.get('skills'):
            line += ' · skills: ' + ', '.join(self.state['skills'])
        if getattr(self.session, 'deep_next', False):
            line += ' · deep next'
        if self.busy():
            doing = {'queued': 'queued', 'waiting': 'waiting for approval'}.get(self.task_status, 'working')
            line = f'{doing}… Esc to interrupt · ' + line
        return line

    def _hook(self, session):
        """Let the session's reader thread tell us about a lost host and expired prompts."""
        _set(session, 'on_lost', self._on_lost)
        _set(session, 'on_expired', self._on_expired)

    def _session_lost(self):
        return self.lost or bool(getattr(self.session, 'lost', False))

    def _on_lost(self):
        """Reader thread: the host went away. Close an idle prompt so the main loop reconnects now."""
        if not self.busy():
            self.wake()

    def _on_expired(self, pending_id):
        """Reader thread: the host closed an approval/menu (timeout, cancel) before it was answered."""
        with self.lock:
            self.expired.add(pending_id)
        approvals.expire()

    def _invalidate(self):
        try:
            self.ps.app.invalidate()
        except Exception:
            pass

    def _model_event(self, data):
        self.state['model'] = 'no model' if data.get('unloaded') else commands.model_label(data.get('path'))

    def apply_idle_events(self):
        """Between turns, pick up what arrived meanwhile (model switches) for the status bar.

        Never during a turn: those events belong to ``run_turn``. Runs on the main thread
        only, which is also the one that starts turns, so the check cannot race a start.
        """
        if self.busy():
            return
        try:
            events = self.session.take_idle_events()
        except Exception:
            return
        for event in events:
            data = event.get('data') if isinstance(event, dict) and isinstance(event.get('data'), dict) else {}
            if event.get('kind') == 'model':
                self._model_event(data)

    def refresh(self):
        """Re-read model, queue, active skills and thinking default (never during a turn)."""
        client = self.session.client
        try:
            st = client.state() or {}
            self.state['model'] = commands.model_label(st.get('model'))
            if st.get('context') and not self.state.get('ctx_max'):
                self.state['ctx_max'] = st['context']
            self.state['queue'] = st.get('queue_length')
            skills = client.skills() or {}
            self.state['skills'] = [str(s.get('name') or '?') if isinstance(s, dict) else str(s)
                                    for s in skills.get('active') or []]
            catalog = skills.get('catalog') or {}
            self.names['skills'] = [s['name'] for s in catalog.get('skills') or [] if isinstance(s, dict)]
            self.state['effort_default'] = (client.thinking() or {}).get('current')
            if not self.names['tools']:
                self.names['tools'] = [t['name'] for t in client.tools() or [] if isinstance(t, dict)]
        except HostLost:
            self.lost = True
        except Exception:  # Best effort: the status bar keeps what it had.
            pass

    # --- key callbacks (prompt thread) -----------------------------------------

    def interrupt(self):
        """Esc/Ctrl+C during a turn: the first asks the engine to stop, the second stops waiting."""
        if not self.busy() or self.interrupts >= 2:
            return
        self.interrupts += 1
        if self.interrupts == 1:
            self.say('Interrupting… (Esc again to stop waiting)', 'yellow')
        else:
            self.say('Not waiting for the engine any longer.', 'yellow')
        threading.Thread(target=self._cancel, name='verna-cancel', daemon=True).start()

    def _cancel(self):
        """Session.cancel() off the prompt thread (the first call waits for the host's answer).

        Retried briefly while the turn thread has not registered its turn yet.
        """
        session = self.session
        end = time.monotonic() + 2
        while True:
            try:
                if session.cancel() is not False:
                    return
            except Exception:
                return
            if not self.busy() or time.monotonic() >= end:
                return
            time.sleep(0.05)

    def request_exit(self):
        try:
            self.ps.app.exit(result=EXIT)
        except Exception:
            pass

    def toggle_thinking(self):
        shown = self.renderer.toggle_thinking()
        self.say('Thinking is shown.' if shown else 'Thinking is hidden.', 'dim')

    def expand_tool(self):
        self.renderer.expand_last_tool()

    # --- turn thread → main thread ------------------------------------------------

    def _pending(self):
        with self.lock:
            return bool(self.requests) or self.turn_done.is_set()

    def wake(self):
        app = self.ps.app
        loop = app.loop

        def close():
            if app.is_running and app.future is not None and not app.future.done():
                app.exit(result=WAKE)

        if loop is None:
            return  # Not running; the main thread checks for work before every prompt.
        try:
            loop.call_soon_threadsafe(close)
        except RuntimeError:
            pass  # That prompt already ended.

    def call_main(self, fn, data):
        future = concurrent.futures.Future()
        with self.lock:
            self.requests.append((fn, data, future))
        self.wake()
        return future.result()

    def _process_requests(self):
        while True:
            with self.lock:
                if not self.requests:
                    return
                fn, data, future = self.requests.pop(0)
                expired = isinstance(data, dict) and data.get('id') in self.expired
            self.flush_text()
            if expired:  # Closed by the host before its prompt could open.
                self.say(approvals.EXPIRED_TEXT, 'yellow')
                future.set_result(None if fn == self._menu else 'no')
                continue
            try:
                future.set_result(fn(data))
            except BaseException as exc:  # The turn thread must always get an answer.
                future.set_result(None if fn == self._menu else 'no')  # Bound methods: == not is.
                if isinstance(exc, KeyboardInterrupt):
                    self.interrupt()

    def _confirm(self, data):
        return approvals.ask_confirm(data, input=self.input, output=self.output)

    def _menu(self, data):
        return approvals.ask_menu(data, input=self.input, output=self.output)

    def pick(self, title, labels):
        choice = approvals.ask_menu({'question': title, 'options': list(labels)}, input=self.input,
                                    output=self.output)
        return labels.index(choice) if choice in labels else None

    # --- events (turn thread) ----------------------------------------------------

    def _whole_lines(self, buf):
        """Split ``buf`` into whole (or wrapped) lines and the unfinished rest."""
        width = max(20, (self.console.width or 80) - 1)
        out = []
        while True:
            if '\n' in buf:
                head, buf = buf.split('\n', 1)
                out.append(head)
            elif len(buf) > width and ' ' in buf[:width]:
                cut = buf.rfind(' ', 0, width)
                out.append(buf[:cut])
                buf = buf[cut + 1:]
            else:
                break
        return ('\n'.join(out) + '\n' if out else ''), buf

    def text_delta(self, s):
        self.flush_thought()
        self.text_buf += s
        # Whole lines only: a partial line would be overdrawn by the live prompt.
        lines, self.text_buf = self._whole_lines(self.text_buf)
        self.renderer.text_delta(lines)

    def thought_delta(self, s):
        if not self.renderer.show_thinking:  # Hidden: nothing is written but the one 'thinking…' line.
            s, self.thought_buf = self.thought_buf + s, ''
            self.renderer.thought(s)
            return
        self.renderer.start_thinking()
        self.thought_buf += s
        lines, self.thought_buf = self._whole_lines(self.thought_buf)
        if lines:
            self.renderer.thought(lines)

    def flush_thought(self):
        if self.thought_buf:
            text, self.thought_buf = self.thought_buf, ''
            self.renderer.thought(text + '\n' if self.renderer.show_thinking else text)

    def flush_text(self):
        self.flush_thought()
        if self.text_buf:
            text, self.text_buf = self.text_buf, ''
            self.renderer.text_delta(text + '\n')

    def on_event(self, event):
        kind = event.get('kind')
        data = event.get('data') if isinstance(event.get('data'), dict) else {}
        try:
            if kind == 'text':
                sub = data.get('kind')
                if sub == 'delta':
                    self.text_delta(str(data.get('text') or ''))
                elif sub == 'reset':
                    self.flush_thought()
                    self.text_buf = ''
                    self.renderer.text_reset()
                elif sub == 'context':
                    for key, name in (('used', 'ctx_used'), ('maximum', 'ctx_max'), ('rate', 'rate')):
                        if data.get(key) is not None:
                            self.state[name] = data[key]
            elif kind == 'thought':
                self.thought_delta(str(data.get('text') or ''))
            elif kind == 'tool':
                self.flush_text()
                self.tool_event(data)
            elif kind == 'task':
                self.task_event(data)
            elif kind == 'progress':
                self.flush_text()
                if isinstance(data.get('steps'), list):
                    self.renderer.plan(data['steps'])
                elif data.get('text'):
                    self.say(data['text'], 'dim')
            elif kind == 'model':
                self._model_event(data)
        except Exception as exc:  # Rendering must never kill the turn.
            self.say(f'(could not show an event: {type(exc).__name__})', 'dim')
        self._invalidate()

    def tool_event(self, data):
        """A tool start/result as the engine publishes it: name, done, detail (arguments
        or result as text) and, on results, status (action_log.outcome)."""
        name = str(data.get('name') or 'tool')
        detail = str(data.get('detail') or '')
        is_plan = name.rsplit(' ', 1)[-1] == 'update_plan'
        if data.get('done'):
            started, summary = self.tool_started.pop(name, (None, ''))
            duration = time.monotonic() - started if started else None
            failed = data.get('ok') is False or bool(data.get('error'))
            status = data.get('status') or ('error' if failed else 'ok')
            if is_plan and tool_ok(status):
                return  # The checklist was shown when the plan was sent.
            self.renderer.tool_result(name, summary, status, duration, detail=detail)
            return
        args = parse_args(detail)
        if is_plan and args is not None and isinstance(args.get('plan'), list):
            self.tool_started[name] = (time.monotonic(), 'plan')
            self.renderer.checklist(args['plan'])
            return
        summary = tool_summary(name, detail)
        self.tool_started[name] = (time.monotonic(), summary)
        self.renderer.tool_start(name, summary)

    def task_event(self, data):
        """The turn's task waits behind another request, or for an approval."""
        status = data.get('status')
        if status == 'queued':
            if data.get('queued_behind') and self.task_status != 'queued':
                self.task_status = 'queued'
                self.say('Queued behind another request…', 'dim')
        elif status == 'waiting':
            self.task_status = 'waiting'
        elif status is not None:
            self.task_status = None

    # --- turns -------------------------------------------------------------------

    def _turn_thread(self, text, attachments, autonomous):
        try:
            self.result = self.session.run_turn(
                text, attachments=attachments, autonomous=autonomous, on_event=self.on_event,
                on_confirm=lambda data: self.call_main(self._confirm, data),
                on_menu=lambda data: self.call_main(self._menu, data))
        except HostLost:
            self.lost = True
            self.result = TurnResult('', 'interrupted')
        except Exception as exc:
            self.result = TurnResult(f'{type(exc).__name__}: {exc}', 'error')
        finally:
            self.turn_done.set()
            self.wake()

    def send(self, text, autonomous=False):
        body, attachments = commands.parse_mentions(text, self.session.folder)
        if self.shell_context:
            body = '\n\n'.join(self.shell_context) + ('\n\n' + body if body else '')
            self.shell_context.clear()
        if not body.strip() and not attachments:
            return
        self._send_body(body, attachments, autonomous)

    def _send_body(self, body, attachments, autonomous, retry=True):
        self.result = None
        self.interrupts = 0
        self.text_buf = self.thought_buf = ''
        self.tool_started.clear()
        self.task_status = None
        with self.lock:
            self.expired.clear()
        self.turn_done.clear()
        worker = threading.Thread(target=self._turn_thread, args=(body, attachments, autonomous),
                                  name='verna-turn', daemon=True)
        worker.start()
        self._busy_loop()
        worker.join(5)
        self.task_status = None
        self.flush_text()
        self.renderer.finish()
        _set(self.session, 'deep_next', False)
        result = self.result or TurnResult('', 'error')
        if (retry and result.status == 'interrupted' and getattr(self.session, 'sent', True) is False
                and self._session_lost()):
            # The host was gone before the message left: reconnect and send it there.
            if self.ensure_host():
                self._send_body(body, attachments, autonomous, retry=False)
            return
        if result.status in ('cancelled', 'interrupted') and not self.lost:
            self.say('Interrupted.', 'yellow')
        elif result.status == 'incomplete':
            self.say('The answer was cut short.', 'yellow')
        elif result.status == 'error':
            self.say('The request failed.' + (f' {result.text}' if result.text else ''), 'red')
        if not self.lost and not getattr(self.session, 'lost', False):
            self.refresh()
        if self.exit_requested:
            self.exit_requested = False
            self.queued.clear()
            if self.confirm_exit():
                self.exit_now = True

    def _busy_loop(self):
        while True:
            self._process_requests()
            if self.turn_done.is_set():
                self._process_requests()
                return
            self.ps.app.erase_when_done = True
            try:
                with self._above_prompt():
                    line = self.ps.prompt(PROMPT, default=self.draft, pre_run=self._close_if_pending)
            except EOFError:
                line = EXIT
            except KeyboardInterrupt:
                line = WAKE
                self.interrupt()
            finally:
                self.ps.app.erase_when_done = False
            if line is WAKE:
                self.draft = self.ps.default_buffer.text
                continue
            self.draft = ''
            if line is EXIT:
                self.exit_requested = True
                self.interrupt()
            elif line.strip():
                self.queued.append(line)
                first = line.strip().splitlines()[0]
                self.say(f'Queued: {first[:80]}', 'dim')

    @contextlib.contextmanager
    def _above_prompt(self):
        """While the live prompt runs, our console prints above it (not sys.stdout)."""
        if not self._own_console:
            yield
            return
        proxy = StdoutProxy(raw=True)
        saved = self.console.file
        saved_err = sys.stderr
        self.console.file = proxy
        sys.stderr = proxy  # Stray warnings must not garble the prompt line either.
        try:
            yield
        finally:
            sys.stderr = saved_err
            self.console.file = saved
            proxy.close()

    def _close_if_pending(self):
        if self._pending():
            self.ps.app.exit(result=WAKE)

    # --- commands and shell ------------------------------------------------------

    def shell(self, cmd):
        if not cmd:
            self.say('Usage: !<command>', 'yellow')
            return
        self.say(f'$ {cmd}', 'dim')
        try:
            res = commands.run_shell(cmd, self.session.folder)
        except KeyboardInterrupt:
            self.say('Command interrupted.', 'yellow')
            return
        except OSError as exc:
            self.say(f'Could not run the command: {exc}', 'red')
            return
        output = res.output.rstrip('\n')
        if output:
            self.say(output)
        self.say(f'(exit {res.code}) The output goes with your next message.', 'dim')
        context = f'[Output of !{cmd} (exit {res.code})]\n{output}'
        if len(context) > SHELL_CONTEXT_LIMIT:
            context = context[:SHELL_CONTEXT_LIMIT] + '\n[… output truncated]'
        self.shell_context.append(context)

    def handle(self, line):
        if not line.strip():
            return
        if line.startswith('!'):
            self.shell(line[1:].strip())
            return
        if not self.ensure_host():
            return
        try:
            try:
                result = commands.dispatch(line, self.ctx)
            except HostLost:  # Lost while the command ran: reconnect and run it once more there.
                self.lost = True
                if not self.ensure_host():
                    return
                result = commands.dispatch(line, self.ctx)
        except HostLost:
            self.lost = True
            return
        except Exception as exc:  # A failing command must not end the session.
            self.say(f'The command failed: {type(exc).__name__}: {exc}', 'red')
            return
        if result is None:
            self.send(line)
            return
        if result.output:
            self.say(result.output)
        if result.refresh:
            self.refresh()
        if result.exit:
            if self.confirm_exit():
                self.exit_now = True
        elif result.send is not None:
            self.send(result.send, autonomous=result.autonomous)

    def confirm_exit(self):
        owned = getattr(self.session.connection, 'owned', None)
        if not owned:
            return True
        try:
            others = int(owned[1].client_count()) - 1
        except Exception:
            return True
        if others < 1:
            return True
        noun = 'terminal is' if others == 1 else 'terminals are'
        self.say(f'{others} other {noun} using this engine. Exit anyway? [y/N]', 'yellow')
        try:
            answer = PromptSession(input=self.input, output=self.output).prompt('> ')
        except (EOFError, KeyboardInterrupt):
            return False
        return answer.strip().lower() in ('y', 'yes')

    # --- failover ----------------------------------------------------------------

    def ensure_host(self):
        """Before a message or command: if the host went away meanwhile, reconnect first so
        nothing typed is lost. False (and the REPL ends with code 1) when that fails."""
        self.apply_idle_events()  # Also notices a stream that ended while idle.
        if not self._session_lost():
            return True
        if self.reconnect():
            return True
        self.exit_code = 1
        self.exit_now = True
        return False

    def reconnect(self):
        old = self.session
        self.say('Lost the connection to the Verna engine. Reconnecting…', 'yellow')
        cid = commands.current_conversation(old)
        try:
            old.close()  # Stops its event reader; the caller still closes the connection it gave us.
        except Exception:
            pass
        for conn in self.created_connections:
            try:
                conn.close()
            except Exception:
                pass
        self.created_connections.clear()
        try:
            if self.connect is bootstrap.connect:
                connection = self.connect(old.folder, on_wait=lambda: self.say(
                    'The engine is shutting down; waiting to take over…', 'yellow'))
            else:
                connection = self.connect(old.folder)
            self.created_connections.append(connection)
            options = dataclasses.replace(self.options, prompt=None, print_mode=False, continue_latest=False,
                                          resume=str(cid) if cid is not None else None, model=None,
                                          autonomous=False, effort=old.effort, permission=old.permission)
            new = self.session_factory(connection, old.folder, options)
        except Exception as exc:  # Any failure here is reported; the REPL then ends with code 1.
            self.say(f'Could not reconnect: {exc}', 'red')
            return False
        self.created_sessions.append(new)
        _set(new, 'permission', old.permission)
        _set(new, 'effort', old.effort)
        self._hook(new)
        self.session = new
        self.ctx.session = new
        self.lost = False
        self.refresh()
        self.say(f'Reconnected (engine: {commands.owner_label(new.connection)}).', 'yellow')
        return True

    # --- main loop ---------------------------------------------------------------

    def _prompt_idle(self):
        draft, self.draft = self.draft, ''
        try:
            line = self.ps.prompt(PROMPT, default=draft, pre_run=self._close_if_lost)
        except EOFError:
            return EOF
        except KeyboardInterrupt:
            return ''
        if line is WAKE:  # The host went away; keep what was typed for after the reconnect.
            self.draft = self.ps.default_buffer.text
        return line

    def _close_if_lost(self):
        if self._session_lost():
            self.ps.app.exit(result=WAKE)

    def run(self) -> int:
        keys.install_shift_enter()
        self.refresh()
        self.say(banner(self.session, self.state.get('model') or 'no model'), 'bold')
        self.say('Type /help for commands. Enter sends, Shift+Enter adds a line, Esc interrupts.', 'dim')
        notice = commands.folder_notice(self.session, getattr(self.session.client, 'folder', None))
        if notice:
            self.say(notice, 'yellow')
        try:
            if self.options.resume is True and commands.current_conversation(self.session) is None:
                self.handle('/resume')  # `verna -r` without an id: pick one of this folder's chats.
            if self.options.prompt:
                self.send(self.options.prompt, autonomous=bool(self.options.autonomous))
            while not self.exit_now:
                if self.lost or getattr(self.session, 'lost', False):
                    if not self.reconnect():
                        return 1
                    continue
                self.apply_idle_events()
                line = self.queued.pop(0) if self.queued else self._prompt_idle()
                if line is WAKE:
                    continue
                if line is EOF:
                    break
                if line is EXIT:
                    if self.confirm_exit():
                        break
                    continue
                try:
                    self.handle(line)
                except KeyboardInterrupt:
                    self.say('Interrupted.', 'yellow')
            return self.exit_code
        finally:
            for made in self.created_sessions:  # The caller closes the session it gave us.
                try:
                    made.close()
                except Exception:
                    pass
            for conn in self.created_connections:  # The caller closes the connection it gave us.
                try:
                    conn.close()
                except Exception:
                    pass


def run(session, options, *, input=None, output=None, stdout=None, **kw) -> int:
    """Run the interactive session until the user leaves. Returns the exit code.

    ``stdout`` is the terminal to write to when ``sys.stdout`` is redirected (an engine
    owned by this process logs there); the prompt and the console both use it."""
    if output is None and stdout is not None:
        output = create_output(stdout=stdout)
    # One app session so the stdout proxy and the inline prompts share this input/output.
    with create_app_session(input=input, output=output):
        return Repl(session, options, input=input, output=output, stdout=stdout, **kw).run()
