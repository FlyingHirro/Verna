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

    def check(self):
        if self.parent:
            self.parent.check()
        if self.event.is_set() or self.closed.is_set():
            raise OperationStopped('cancelled')
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise OperationStopped('timeout')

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