"""Cooperative cancellation and absolute monotonic deadlines across nested work."""
import contextvars
import threading
import time
import subprocess
from contextlib import contextmanager

_current = contextvars.ContextVar('verna_execution', default=None)


class OperationStopped(RuntimeError):
    def __init__(self, status):
        self.status = status
        super().__init__('Task deadline exceeded.' if status == 'timeout' else 'Task cancelled.')


class ExecutionControl:
    def __init__(self, event=None, timeout=None, parent=None):
        self.event = event if event is not None else threading.Event()
        self.parent = parent
        self.deadline = time.monotonic() + timeout if timeout is not None else None
        self.closed = threading.Event()
        # Set by a read-only scope that lets argv-only read-only probes through
        # (tools.capabilities.READ_ONLY_COMMANDS). Nested scopes inherit it, so a child
        # conversation's own turn scope keeps the parent's opt-in.
        self.readonly_commands = bool(getattr(parent, 'readonly_commands', False)
                                      or getattr(current(), 'readonly_commands', False))

    def check(self):
        if self.parent:
            self.parent.check()
        if self.event.is_set() or self.closed.is_set():
            raise OperationStopped('cancelled')
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise OperationStopped('timeout')

    def stopped(self):
        """'cancelled' or 'timeout' once a cancellation or a deadline reaches this scope.

        A normal turn end (closed only) is not a stop: command sessions outlive their turn
        and end with their command, its own timeout, or an explicit terminate (B75).
        """
        node = self
        while node is not None:
            if node.event.is_set():
                return 'cancelled'
            if node.deadline is not None and time.monotonic() >= node.deadline:
                return 'timeout'
            node = node.parent
        return None

    def remaining(self, maximum):
        self.check()
        if self.parent:
            maximum = self.parent.remaining(maximum)
        return min(maximum, max(0.001, self.deadline - time.monotonic())) if self.deadline is not None else maximum

    def wait(self, event, timeout):
        end = time.monotonic() + self.remaining(timeout)
        while True:
            self.check()
            if event.is_set():
                self.check()
                return True
            left = end - time.monotonic()
            if left <= 0:
                self.check()
                return False
            event.wait(min(.05, left))


def current():
    return _current.get()


def check():
    if current():
        current().check()


@contextmanager
def scope(control):
    token = _current.set(control)
    try:
        control.check()
        yield control
    finally:
        _current.reset(token)


@contextmanager
def helper_scope(label):
    """Model requests made on a conversation's behalf that are not its prompt.

    Vision descriptions, context summaries and research planning inherit the
    turn's control (cancellation, deadline) but must not count as the owning
    conversation for llama.cpp's slot snapshots (prompt_cache.py): otherwise
    their KV replaces the conversation's without a save, and a later save
    stores the helper's tokens under the conversation's name.
    """
    parent = current()
    control = ExecutionControl(parent=parent)
    control.info = {**(getattr(parent, 'info', None) or {}), 'agent_id': 'helper:' + str(label)}
    for name in ('request_id', 'protocol'):
        if hasattr(parent, name):
            setattr(control, name, getattr(parent, name))
    with scope(control):
        yield control


def wait(event, timeout):
    return current().wait(event, timeout) if current() else event.wait(timeout)


def wait_process(proc, timeout):
    """Kill the process tree on stop or local timeout, then reap it."""
    end = time.monotonic() + timeout
    try:
        while proc.poll() is None:
            check()
            if time.monotonic() >= end:
                return True
            try:
                proc.wait(timeout=min(.05, max(.001, end - time.monotonic())))
            except subprocess.TimeoutExpired:
                pass
        check()
        return False
    finally:
        if proc.poll() is None:
            import psutil
            try:
                parent = psutil.Process(proc.pid)
                for child in parent.children(recursive=True):
                    try:
                        child.kill()
                    except psutil.NoSuchProcess:
                        pass
                parent.kill()
            except psutil.NoSuchProcess:
                pass
            proc.wait(timeout=10)


def task_turn(method):
    """Compatibility entry point; lifecycle ownership lives in the runtime harness."""
    from App.runtime_harness import task_turn as decorate
    return decorate(method)