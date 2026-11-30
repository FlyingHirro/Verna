"""Bounded process-local inference scheduling shared by chat, vision and helpers."""
import itertools
import os
import threading
import time
from contextlib import contextmanager
from tools import execution_control as execution


class InferenceQueue:
    def __init__(self, limit=1):
        self.limit = max(1, int(limit))
        self.condition = threading.Condition()
        self.waiting = []
        self.sequence = itertools.count()
        self.active = 0

    @contextmanager
    def slot(self, priority=1):
        started = time.monotonic()
        ticket = (priority, next(self.sequence), started)
        acquired = False
        with self.condition:
            self.waiting.append(ticket)
            try:
                while True:
                    execution.check()
                    # Background work ages into interactive priority after 15s.
                    now = time.monotonic()
                    first = min(self.waiting, key=lambda t: (max(0, t[0] - int((now-t[2])/15)), t[1]))
                    if self.active < self.limit and first == ticket:
                        self.waiting.remove(ticket)
                        self.active += 1
                        acquired = True
                        break
                    self.condition.wait(.05)
            finally:
                if not acquired:
                    self.waiting.remove(ticket)
                    self.condition.notify_all()
        try:
            yield round((time.monotonic()-started)*1000, 2)
        finally:
            with self.condition:
                self.active -= 1
                self.condition.notify_all()


QUEUE = InferenceQueue(os.environ.get('VERNA_INFERENCE_CONCURRENCY', '1'))


def slot(priority=None):
    if priority is None:
        owner = execution.current()
        while owner is not None and not hasattr(owner, 'info'):
            owner = owner.parent
        info = getattr(owner, 'info', {})
        priority = 0 if info.get('agent_id') == 'parent' else 1
    return QUEUE.slot(priority)
