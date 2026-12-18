"""Bounded command sessions owned by the conversation, with recoverable output."""
import atexit
import codecs
import errno
import copy
import collections
import contextvars
import os
import re
import socket
import subprocess
import threading
import time
import uuid

from tools import execution_control as execution
from tools.owned_process import owned_process
from tools.toolkit_support import schema, prop, result
from tools.tool_result import dumps

MAX_SESSIONS = 8
MAX_RETAINED_CHARS = 1_000_000  # per stream; older output is explicitly reported
RETENTION_SECONDS = 300  # how long a finished, read session's output stays replayable
READY_POLL_SECONDS = .1
READY_LOG_OVERLAP = 4096  # rescanned characters, so a line split across reads still matches
READY_ERROR = "ready must be 'port:<1-65535>' or 'log:<regex>'"
_lock = threading.RLock()
_sessions = {}

# A 10 s cap made a 5-minute build cost 4-5 model rounds of polling; waiting longer costs
# nothing, because the wait ends when the command does and cancel still interrupts it.
POLL_MAX_MS = 120000

SCHEMA = schema('process_session',
    'Read, send stdin to, or terminate a command session returned by run_command/execute_code. '
    'A session lives until its command ends, you terminate it, or its hard timeout passes; a '
    'later turn of the same conversation can poll, write, resize or terminate it, and finished '
    'sessions stay readable for about 5 minutes. Output is paginated; '
    'poll until running=false and check exit_code before reporting completion.', {
        'session_id': prop(),
        'action': prop(enum=['poll', 'write', 'resize', 'terminate']),
        'stdin': prop(description='Text sent exactly as supplied, including any required newline.'),
        'close_stdin': prop('boolean', description='Close stdin after writing, signalling EOF.'),
        'rows': prop('integer', minimum=2, maximum=300),
        'cols': prop('integer', minimum=10, maximum=500),
        'yield_time_ms': prop('integer', minimum=0, maximum=POLL_MAX_MS,
                              description='How long to wait; returns as soon as the command ends.'),
        'max_output_chars': prop('integer', minimum=256, maximum=64000, default=32000),
        'stdout_offset': prop('integer', minimum=0, description='Replay output from this absolute character offset.'),
        'stderr_offset': prop('integer', minimum=0),
    }, ['session_id', 'action'])


def number(args, key, default, low, high, integer=False):
    value = args.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f'{key} must be a number')
    if not low <= value <= high or integer and int(value) != value:
        raise ValueError(f'{key} must be between {low} and {high}')
    return int(value) if integer else float(value)


class _Output:
    def __init__(self):
        self.parts = collections.deque()
        self.start = self.end = self.cursor = 0

    def append(self, text):
        if not text:
            return
        self.parts.append(text)
        self.end += len(text)
        while self.end - self.start > MAX_RETAINED_CHARS:
            excess = self.end - self.start - MAX_RETAINED_CHARS
            first = self.parts.popleft()
            discard = min(len(first), excess)
            self.start += discard
            if discard < len(first):
                self.parts.appendleft(first[discard:])

    def text_from(self, offset):
        """Retained text from ``offset`` to the end, without moving the read cursor."""
        return ''.join(self.parts)[max(offset, self.start) - self.start:]

    def read(self, offset, limit):
        wanted = self.cursor if offset is None else offset
        if isinstance(wanted, bool) or not isinstance(wanted, int) or wanted < 0 or wanted > self.end:
            raise ValueError(f'output offset must be an integer between 0 and {self.end}')
        actual = max(wanted, self.start)
        text = ''.join(self.parts)[actual - self.start:actual - self.start + limit]
        next_offset = actual + len(text)
        self.cursor = next_offset
        return {'text': text, 'offset': actual, 'next_offset': next_offset,
                'total_chars': self.end, 'dropped_chars': max(0, self.start - wanted),
                'truncated': next_offset < self.end}


class CommandSession:
    def __init__(self, argv, cwd, env, timeout, args, origin_tool, cleanup=None):
        self.id = uuid.uuid4().hex
        self.control = execution.current()
        self.cwd = cwd
        self.argv = list(argv)
        self.tty = args.get('tty', False)
        self.rows = number(args, 'rows', 30, 2, 300, integer=True)
        self.cols = number(args, 'cols', 120, 10, 500, integer=True)
        self.env = env
        self.timeout = timeout
        self.expected_exit_codes = list(args.get('expected_exit_codes', [0]))
        self.cleanup = cleanup
        self.origin = {'tool': origin_tool, 'args': copy.deepcopy(args)}
        self.lease_token = None
        self.started = time.monotonic()
        self.last_access = self.started
        self.lock = threading.RLock()
        self.input_lock = threading.Lock()
        self.stop = threading.Event()
        self.ready = threading.Event()
        self.finished = threading.Event()
        self.stdout, self.stderr = _Output(), _Output()
        self.proc = None
        self.exit_code = None
        self.status = 'ok'
        self.termination_requested = False
        self.stopped_by_request = False
        self.error = None
        self.terminal_reported = False
        context = contextvars.copy_context()
        self.worker = threading.Thread(target=lambda: context.run(self._run),
                                       name='verna-command-' + self.id[:8], daemon=True)

    def _drain(self, pipe, output):
        decoder = codecs.getincrementaldecoder('utf-8')('replace')
        try:
            while True:
                chunk = os.read(pipe.fileno(), 8192)
                if not chunk:
                    break
                with self.lock:
                    output.append(decoder.decode(chunk))
            with self.lock:
                output.append(decoder.decode(b'', final=True))
        except OSError as exc:
            # A POSIX pty master reports EIO, not end of file, once the command has exited.
            if not (self.tty and exc.errno == errno.EIO):
                with self.lock:
                    self.error = self.error or f'Cannot read command output: {exc}'
            else:
                with self.lock:
                    output.append(decoder.decode(b'', final=True))
        finally:
            pipe.close()

    def _run(self):
        readers = []
        try:
            if self.tty:
                from tools.terminal_process import terminal_process
                factory = terminal_process
                dimensions = {'rows': self.rows, 'cols': self.cols}
            else:
                factory, dimensions = owned_process, {}
            with factory(self.argv, cwd=self.cwd, env=self.env, **dimensions,
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, bufsize=0) as proc:
                self.proc = proc
                for pipe, output in ((proc.stdout, self.stdout), (proc.stderr, self.stderr)):
                    if pipe is None:
                        continue
                    reader = threading.Thread(target=self._drain, args=(pipe, output), daemon=True)
                    readers.append(reader)
                    reader.start()
                self.ready.set()
                while proc.poll() is None:
                    if self.stop.wait(.02):
                        self.status = 'ok' if self.termination_requested else 'cancelled'
                        self.stopped_by_request = self.termination_requested
                        break
                    if self.control is not None:
                        reason = self.control.stopped()
                        if reason:
                            raise execution.OperationStopped(reason)
                    # No idle kill: the model may drive a yielded server through
                    # other tools for long stretches. Its own timeout bounds it; a
                    # cancellation or deadline ends it, a normal turn end does not (B75).
                    if time.monotonic() - self.started >= self.timeout:
                        self.status = 'timeout'
                        break
            self.exit_code = proc.returncode
        except execution.OperationStopped as exc:
            self.status, self.error = exc.status, str(exc)
        except Exception as exc:
            self.status, self.error = 'error', f'{type(exc).__name__}: {exc}'
        finally:
            self.ready.set()
            if self.proc is not None:
                self.exit_code = self.proc.returncode
                if self.proc.stdin:
                    try:
                        self.proc.stdin.close()
                    except OSError:
                        pass
            for reader in readers:
                reader.join(timeout=2)
            if self.cleanup is not None:
                try:
                    self.cleanup()
                except OSError as exc:
                    self.error = self.error or f'Cannot clean command temporary files: {exc}'
                self.cleanup = None
            if self.lease_token is not None:
                from tools.operation_guard import release_command_lease
                release_command_lease(self.lease_token)
            self.finished.set()

    def wait(self, seconds):
        # Caller cancellation remains an exception, so the harness stops the turn.
        if not execution.wait(self.finished, seconds):
            execution.check()

    def report(self, args):
        budget = number(args, 'max_output_chars', 32000, 256, 64000, integer=True)
        with self.lock:
            def available(output, offset):
                wanted = output.cursor if offset is None else offset
                if type(wanted) is not int or wanted < 0 or wanted > output.end:
                    raise ValueError(f'output offset must be an integer between 0 and {output.end}')
                return max(0, output.end - max(wanted, output.start))
            out_available = available(self.stdout, args.get('stdout_offset'))
            err_available = available(self.stderr, args.get('stderr_offset'))
            # Reserve room for both streams, then lend unused room to the other.
            out_limit = min(out_available, budget // 2)
            err_limit = min(err_available, budget - out_limit)
            out_limit = min(out_available, budget - err_limit)
            stdout = self.stdout.read(args.get('stdout_offset'), out_limit)
            stderr = self.stderr.read(args.get('stderr_offset'), err_limit)
            data = {'session_id': self.id, 'running': not self.finished.is_set(),
                    'tty': self.tty, 'output_format': 'utf8-vt' if self.tty else 'text',
                    'terminal_size': {'rows': self.rows, 'cols': self.cols} if self.tty else None,
                    'cwd': self.cwd, 'exit_code': self.exit_code,
                    'expected_exit_codes': self.expected_exit_codes,
                    'exit_code_expected': self.exit_code in self.expected_exit_codes if self.finished.is_set() else None,
                    'timed_out': self.status == 'timeout', 'cancelled': self.status == 'cancelled',
                    'terminated': self.stopped_by_request and self.finished.is_set(),
                    'stdout': stdout.pop('text'), 'stderr': stderr.pop('text'),
                    'stdout_page': stdout, 'stderr_page': stderr,
                    'truncated': stdout['truncated'] or stderr['truncated'],
                    'output_lost': stdout['dropped_chars'] > 0 or stderr['dropped_chars'] > 0,
                    'elapsed_seconds': round(time.monotonic() - self.started, 3)}
            if self.error:
                data['error'] = self.error
            if self.status != 'ok':
                data['status'] = self.status
            if not data['running']:
                self.terminal_reported = True
                # Python 3.14 retains a native Windows thread handle until join,
                # even after the worker set its completion event.
                self.worker.join(timeout=.2)
            return data


def _prune():
    now = time.monotonic()
    for identity, session in list(_sessions.items()):
        if session.finished.is_set() and now - session.last_access >= RETENTION_SECONDS and (
                session.terminal_reported or session.control is not None and session.control.closed.is_set()):
            session.worker.join(timeout=.2)
            _sessions.pop(identity, None)


def active_sessions(control=None):
    """The harness can block completion while commands in this turn still run."""
    owner = execution.current() if control is None else control
    with _lock:
        return [s.id for s in _sessions.values() if s.control is owner and not s.finished.is_set()]


def pending_outcomes(control=None):
    """Yielded commands need one terminal report, even if they finished quickly."""
    owner = execution.current() if control is None else control
    with _lock:
        return [s.id for s in _sessions.values()
                if s.control is owner and s.finished.is_set() and not s.terminal_reported]


def origin(identity):
    """Audit terminal polls against the original mutating operation."""
    with _lock:
        session = _sessions.get(identity)
        if not _accessible(session):
            return None
        return copy.deepcopy(session.origin)


def retained_output(identity, *, with_loss=False):
    """(stdout, stderr) as retained, without moving the read cursors; None for an unknown session.

    A report holds only max_output_chars; test receipts need the runner's summary, which comes last.
    """
    with _lock:
        session = _sessions.get(identity)
    if session is None or not _accessible(session):
        return None
    with session.lock:
        output = session.stdout.text_from(0), session.stderr.text_from(0)
        if with_loss:
            return (*output, bool(session.stdout.start or session.stderr.start))
        return output


def terminate_sessions(control=None):
    owner = execution.current() if control is None else control
    with _lock:
        sessions = [s for s in _sessions.values() if s.control is owner and not s.finished.is_set()]
    for session in sessions:
        session.stop.set()
    for session in sessions:
        session.finished.wait(3)
        if session.finished.is_set():
            session.worker.join(timeout=.2)


close_sessions = terminate_sessions


def parse_ready(value):
    """``'port:5173'`` -> ('port', 5173); ``'log:<regex>'`` -> ('log', compiled). None when absent."""
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 500:
        raise ValueError(READY_ERROR)
    kind, _, rest = value.partition(':')
    if kind == 'port' and re.fullmatch(r'[1-9][0-9]{0,4}', rest, re.ASCII) and int(rest) <= 65535:
        return 'port', int(rest)
    if kind == 'log' and rest:
        try:
            return 'log', re.compile(rest, re.MULTILINE)
        except re.error as exc:
            raise ValueError(f'ready log regex is invalid: {exc}') from None
    raise ValueError(READY_ERROR)


def port_open(port):
    """Something accepts TCP connections on this machine's loopback port (IPv4, then IPv6).

    A loopback handshake completes in well under a millisecond; the short timeout only
    bounds Windows, which retries a refused connect for about a second.
    """
    for host in ('127.0.0.1', '::1'):
        try:
            with socket.create_connection((host, port), timeout=.1):
                return True
        except OSError:
            continue
    return False


class _ReadyProbe:
    def __init__(self, session, spec):
        self.session, (self.kind, self.target) = session, spec
        self.scanned = [0, 0]

    def __call__(self):
        if self.kind == 'port':
            return port_open(self.target)
        texts = []
        with self.session.lock:
            for index, output in enumerate((self.session.stdout, self.session.stderr)):
                texts.append(output.text_from(max(0, self.scanned[index] - READY_LOG_OVERLAP)))
                self.scanned[index] = output.end
        # Search outside the lock: a slow pattern must never stall the output readers.
        return any(self.target.search(text) for text in texts)


def _await_ready(session, spec, seconds):
    """Wait until ``spec`` holds, the command ends, or ``seconds`` pass; True when ready."""
    ready = _ReadyProbe(session, spec)
    end = time.monotonic() + seconds
    while True:
        if ready():
            return True
        if session.finished.is_set():
            return ready()  # A log line written just before exit still counts.
        left = end - time.monotonic()
        if left <= 0:
            return False
        session.wait(min(READY_POLL_SECONDS, left))


def launch(argv, cwd, env, timeout, args, cleanup=None, origin_tool='run_command', foreground=None):
    """Start a command and wait for it: until it ends, ``yield_time_ms``, or ``foreground`` seconds.

    A command still running after that wait keeps running as a background session (the
    report says ``running`` and ``backgrounded``); ``timeout`` stays its hard limit. A session
    in the background holds no file lease, so the model can keep reading and editing files
    while a dev server or watcher runs.

    With ``args['ready']`` (``port:N`` or ``log:<regex>``) the wait also ends as soon as the
    command is ready; the report then says ``ready`` (and ``ready_reason`` when it is not).
    """
    execution.check()
    if type(args.get('tty', False)) is not bool:
        raise ValueError('tty must be a boolean.')
    from tools.operation_guard import command_resources
    targets = command_resources({**args, 'cwd': cwd})
    expected = args.get('expected_exit_codes', [0])
    if not isinstance(expected, list) or not expected or len(expected) > 32 or any(
            isinstance(code, bool) or not isinstance(code, int) for code in expected):
        raise ValueError('expected_exit_codes must be a nonempty array of at most 32 integers')
    yield_ms = args.get('yield_time_ms')
    if yield_ms is not None:
        number(args, 'yield_time_ms', 0, 0, 10000, integer=True)
    number(args, 'max_output_chars', 32000, 256, 64000, integer=True)
    ready_spec = parse_ready(args.get('ready'))
    port_taken = ready_spec is not None and ready_spec[0] == 'port' and port_open(ready_spec[1])
    from tools import write_sandbox
    argv, env, contained = write_sandbox.wrap(argv, cwd, env)  # SandboxError: refused, never run uncontained
    with _lock:
        _prune()
        if sum(not s.finished.is_set() for s in _sessions.values()) >= MAX_SESSIONS:
            raise ValueError('Too many active command sessions; finish or terminate one first.')
        # Finished sessions are bounded too; retain the most recently accessed. Sessions
        # outlive a normally ended turn until their command ends, so a watch started here
        # can be polled from a later turn of the same conversation (B75).
        if len(_sessions) >= MAX_SESSIONS * 2:
            completed = sorted((s for s in _sessions.values() if s.finished.is_set() and (
                s.terminal_reported or s.control is not None and s.control.closed.is_set())),
                               key=lambda s: s.last_access)
            if completed:
                completed[0].worker.join(timeout=.2)
                _sessions.pop(completed[0].id)
            else:
                raise ValueError('Too many unread command outcomes; poll completed command sessions first.')
        session = CommandSession(argv, cwd, env, timeout, args, origin_tool, cleanup)
        from tools.operation_guard import retain_command_lease, release_command_lease
        session.lease_token = retain_command_lease(session.id, targets)
        _sessions[session.id] = session
        try:
            session.worker.start()
        except BaseException:
            _sessions.pop(session.id, None)
            release_command_lease(session.lease_token)
            raise
    if yield_ms is not None:
        wait = yield_ms / 1000
    elif foreground is not None and foreground < timeout:
        wait = foreground
    else:
        wait = timeout + 10
    try:
        if ready_spec is None:
            session.wait(wait)
        else:
            ready = _await_ready(session, ready_spec, wait)
        report = session.report(args)
    except BaseException:
        session.stop.set()
        session.finished.wait(3)
        raise
    if contained:
        report['sandbox'] = contained
    label = args.get('ready')
    if ready_spec is not None:
        report['ready'] = ready
        if not ready:
            report['ready_reason'] = (
                f"{label} not ready after {round(wait, 1)} s; the command keeps running in the background."
                if report['running'] else
                f"The command exited (exit code {report['exit_code']}) before {label} was ready.")
        if port_taken:
            report['ready_warning'] = (f'Port {ready_spec[1]} already accepted connections before this command '
                                       'started, so readiness may refer to another process.')
    if report['running']:
        _to_background(session)
        if ready_spec is not None and ready:
            report['backgrounded'] = True
            report['note'] = (f'Ready ({label}); it keeps running in the background (hard limit {round(timeout)} s). '
                              'Files stay editable. New errors and its exit appear under "services" in later tool '
                              'results, so there is no need to poll it. Terminate it with process_session.')
        elif yield_ms is None or ready_spec is not None:
            report['backgrounded'] = True
            report['note'] = (f'Still running after {round(wait)} s; it keeps running in the background '
                              f'(hard limit {round(timeout)} s). Files stay editable. Poll or terminate it with '
                              'process_session.')
    return report


def _to_background(session):
    """A command left running between tool calls stops holding the implicit file lease.

    Commands that declared ``resources`` keep exactly what they declared (that is how
    readers and writers coordinate). An undeclared command's lease is the whole
    filesystem, which would block every read and edit while a dev server runs.
    """
    if 'resources' in session.origin['args']:
        return
    from tools.operation_guard import release_command_lease
    with _lock:
        token, session.lease_token = session.lease_token, None
    if token is not None:
        release_command_lease(token)


def _accessible(session):
    """The one lifetime rule for every action: a session is reachable from its own turn and
    from any later turn of the same conversation, until it is pruned (B75). A control's info
    names the conversation that owns the turn; sessions never cross conversations."""
    if session is None:
        return False
    def owner(control):
        return (getattr(control, 'info', None) or {}).get('conversation_id')
    mine, theirs = owner(session.control), owner(execution.current())
    return mine is None or theirs is None or mine == theirs


def _expired_message(session):
    """Say why the session is gone in one wording for every action, so the model re-runs
    the command instead of retrying the id (B75: poll and terminate must agree)."""
    if session is not None:
        return ('Unknown or expired command session: it belongs to another conversation. '
                'Run the command again instead of polling this session_id.')
    return ('Unknown or expired command session: it never existed here, or its command ended '
            'and its output was retained for about 5 minutes. Run the command again instead '
            'of polling this session_id.')


def run(args):
    execution.check()
    action = args.get('action')
    if action not in {'poll', 'write', 'resize', 'terminate'}:
        raise ValueError('action must be poll, write, resize or terminate')
    identity = args.get('session_id')
    with _lock:
        _prune()
        session = _sessions.get(identity)
        if not _accessible(session):
            raise ValueError(_expired_message(session))
        session.last_access = time.monotonic()
    wait_ms = number(args, 'yield_time_ms', 1000, 0, POLL_MAX_MS, integer=True)
    number(args, 'max_output_chars', 32000, 256, 64000, integer=True)
    if action == 'write':
        text = args.get('stdin', '')
        if not isinstance(text, str) or len(text) > 64000:
            raise ValueError('stdin must be text of at most 64000 characters')
        if not text and not args.get('close_stdin'):
            raise ValueError('write requires stdin or close_stdin=true')
        if session.tty:
            # Enter in a Windows terminal is CR; translate pasted newline text.
            text = text.replace('\r\n', '\r').replace('\n', '\r')
        # A bounded pipe write runs off the UI thread. The command owner closes
        # the pipe on cancellation/timeout, unblocking a writer to a stuck child.
        session.wait(0)
        execution.wait(session.ready, 3)
        if session.finished.is_set() or session.proc is None:
            raise ValueError('Command has already finished.')
        error = []
        done = threading.Event()
        def write():
            try:
                with session.input_lock:
                    pipe = session.proc.stdin
                    if pipe is None or pipe.closed:
                        raise ValueError('Command stdin is closed.')
                    if text:
                        pending = memoryview(text.encode('utf-8'))
                        while pending:
                            count = pipe.write(pending)
                            if not count:
                                raise OSError('Command stdin accepted no data.')
                            pending = pending[count:]
                        pipe.flush()
                    if args.get('close_stdin'):
                        pipe.close()
            except (OSError, ValueError) as exc:
                error.append(str(exc))
            finally:
                done.set()
        threading.Thread(target=write, name='verna-command-stdin', daemon=True).start()
        if not execution.wait(done, 3):
            session.stop.set()
            session.finished.wait(3)
            raise ValueError('Command did not consume stdin; session terminated to avoid a blocked write.')
        if error:
            raise ValueError('Cannot write stdin: ' + error[0])
    elif action == 'resize':
        if not session.tty:
            raise ValueError('resize requires a tty=true command session.')
        rows = number(args, 'rows', session.rows, 2, 300, integer=True)
        cols = number(args, 'cols', session.cols, 10, 500, integer=True)
        execution.wait(session.ready, 3)
        if session.finished.is_set() or session.proc is None:
            raise ValueError('Terminal has already finished.')
        session.proc.resize(rows, cols)
        session.rows, session.cols = rows, cols
    elif action == 'terminate':
        session.termination_requested = True
        session.stop.set()
        session.wait(3)
    session.wait(wait_ms / 1000)
    report = pipe_warning((session.origin.get('args') or {}).get('command'), session.report(args))
    # Requested termination is a completed action even though the killed child
    # has a nonzero OS exit code. Preserve that exit code as evidence.
    return encode_report(report)


_FAILURE_MARKERS = re.compile(r'^(?:error(?:\[|:)|FAILED\b|FAIL:|Traceback \(most recent call last\)|'
                              r"thread '.*' panicked|.*\bpanicked at\b|E\s+\w+Error\b|\w+Error: )",
                              re.MULTILINE)


def pipe_warning(command, report):
    """Shell text ``a | tail`` exits with tail's code, so a failing ``a`` reads as success:
    35 real commands (cargo clippy/test piped into tail/head) reported ok over errors. Flag
    it rather than turning on pipefail, which would fail every ``grep | head`` that matches
    nothing and leave it as an unresolved failed command."""
    if (not isinstance(command, str) or report.get('running') or report.get('exit_code') != 0
            or not re.search(r'(?<!\|)\|(?!\|)', command)):
        return report
    text = f"{report.get('stdout') or ''}\n{report.get('stderr') or ''}"
    match = _FAILURE_MARKERS.search(text)
    if match is None:
        return report
    line = text[match.start():].split('\n', 1)[0].strip()[:160]
    return dict(report, warning=(
        f'Exit code 0 is the last command of the pipe; the output shows a failure ("{line}"). '
        'Check the first command: prefix "set -o pipefail;" or echo ${PIPESTATUS[0]}.'))


def encode_report(report):
    if report['terminated'] or (not report['running'] and report.get('exit_code_expected')
                               and report['exit_code'] != 0 and not report.get('status') and not report.get('error')):
        return dumps(report, 'ok')
    if not report['running'] and report.get('exit_code_expected') is False and report['exit_code'] == 0 and not report.get('status'):
        report = dict(report, error=f"Command exited with code {report['exit_code']}; expected {report['expected_exit_codes']}.")
        return dumps(report, 'error')
    return result(report)


@atexit.register
def _shutdown():
    with _lock:
        sessions = list(_sessions.values())
    for session in sessions:
        session.stop.set()
    for session in sessions:
        session.finished.wait(1)
