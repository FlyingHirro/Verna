"""Execution harness: turn ownership and bounded, interruptible model requests.

VernaCore supplies conversation/tool policy; this module owns execution lifetime.
Only the producer touches the SDK iterator and client. The UI/tool thread consumes
chunks through a bounded queue, so cancellation does not depend on another token.
"""
import contextvars
import copy
import functools
import queue
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from tools import execution_control as execution, sleep_inhibit
from tools.model_config import timeout as model_timeout

# Turn methods that run unattended: their whole-turn deadline is 'autonomous_task', not 'task'.
AUTONOMOUS_TURNS = frozenset({'enviar_mensagem_autonoma'})


class StreamSession:
    POLL_SECONDS = .05
    BUFFER_CHUNKS = 64
    CLEANUP_WAIT_SECONDS = .2

    def __init__(self, client_factory, payload, timeout, cancel_event, request_id, protocol):
        self._factory = client_factory
        self._payload = copy.deepcopy(payload)
        self._timeout = timeout
        parent = execution.current()
        external = execution.ExecutionControl(event=cancel_event, parent=parent)
        self.stop = threading.Event()
        self.control = execution.ExecutionControl(event=self.stop, timeout=timeout, parent=external)
        self.control.info = dict(getattr(parent, 'info', {}))
        self.control.request_id, self.control.protocol = request_id, protocol
        self.buffer = queue.Queue(maxsize=self.BUFFER_CHUNKS)
        self.finished = threading.Event()
        self.error = None
        context = contextvars.copy_context()
        self.worker = threading.Thread(target=lambda: context.run(self._pump),
                                       name='verna-model-stream', daemon=True)

    def _pump(self):
        try:
            with execution.scope(self.control), self._factory(timeout=self._timeout) as client:
                stream = client.chat(**{**self._payload, 'stream': True})
                try:
                    for chunk in stream:
                        while True:
                            self.control.check()
                            try:
                                self.buffer.put(chunk, timeout=self.POLL_SECONDS)
                                break
                            except queue.Full:
                                continue
                finally:
                    stream.close()
        except BaseException as exc:
            self.error = exc
        finally:
            self.finished.set()

    def __iter__(self):
        return self

    def __next__(self):
        while True:
            self.control.check()
            try:
                return self.buffer.get(timeout=self.POLL_SECONDS)
            except queue.Empty:
                if self.finished.is_set():
                    # Recheck: a final chunk may have arrived at the timeout.
                    if not self.buffer.empty():
                        continue
                    if self.error is not None:
                        raise self.error
                    raise StopIteration

    def close(self):
        if not self.finished.is_set():
            self.stop.set()
        # A transport that ignores cancellation may outlive the consumer. Keep
        # ownership until its worker really exits; never close its live generator
        # from another thread or let it dispatch tools in the background.
        self.worker.join(timeout=self.CLEANUP_WAIT_SECONDS)


class RuntimeHarness:
    def __init__(self):
        self._lock = threading.Lock()
        self._active_stream = None

    @staticmethod
    def parallel_reads(function, calls):
        """Run a compatible batch with inherited controls and ordered results.

        The caller selects known reads or mutually compatible scoped commands.
        Unknown effects and conflicting writes never enter this pool together.
        Join all workers before returning so a cancelled batch cannot leak work
        into a subsequent model request or turn.
        """
        with ThreadPoolExecutor(max_workers=min(4, len(calls)),
                                thread_name_prefix='verna-read') as pool:
            futures = [pool.submit(contextvars.copy_context().run, function, *call)
                       for call in calls]
            return [future.result() for future in futures]

    @contextmanager
    def stream(self, client_factory, payload, timeout, cancel_event, request_id, protocol):
        waiting = execution.ExecutionControl(event=cancel_event, timeout=timeout, parent=execution.current())
        while True:
            waiting.check()
            with self._lock:
                previous = self._active_stream
                if previous is None or previous.finished.is_set():
                    session = StreamSession(client_factory, payload, waiting.remaining(timeout), cancel_event, request_id, protocol)
                    self._active_stream = session
                    try:
                        session.worker.start()
                    except BaseException:
                        self._active_stream = None
                        raise
                    break
            # A subsequent turn can queue safely while a cancelled transport is
            # shutting down. Waiting consumes the same deadline and is cancellable.
            waiting.wait(previous.finished, waiting.remaining(timeout))
        try:
            yield session
        finally:
            session.close()

    def run_turn(self, owner, method, *args, **kwargs):
        if not owner._turn_lock.acquire(blocking=False):
            raise RuntimeError('This conversation already has an active request.')
        control = None
        turn_returned = False
        previous_level = getattr(owner, '_permission_level', None)
        previous_grants = getattr(owner, '_permission_grants', None)
        previous_envelope = getattr(owner, '_envelope', None)
        previous_origin = getattr(owner, '_task_origin', None)
        try:
            owner._plan = None
            owner._failed_tool_batches = 0
            owner._checkpoint_dirty = False
            owner._turn_outcome = {}
            owner._completion_evidence = {}
            owner._completion_assessment = None
            owner._auto_approvals = None
            if method.__name__ in AUTONOMOUS_TURNS:
                from tools import permissions
                owner._permission_grants = set()
                owner._envelope = permissions.new_envelope()
                if getattr(owner, '_defer_approvals', False):
                    from App.auto_approvals import ApprovalBatch
                    owner._auto_approvals = ApprovalBatch()
            owner._turn_actions = []
            owner._pending_checks = {}
            owner.historico[:] = [m for m in owner.historico if not m.get('_plan_context')]
            if not owner._desktop_task_id:
                owner._cancelar_autonomo.clear()
            # Read stamps live for the whole conversation: a file read in an earlier turn may
            # be replaced while unchanged, and an outside change since that read is a conflict.
            owner._verification = None
            owner._failed_attempts = {}
            owner._failed_mutations = {}
            owner._restart_pending_mutations = set()
            deadline = 'autonomous_task' if method.__name__ in AUTONOMOUS_TURNS else 'task'
            control = execution.ExecutionControl(owner._cancelar_autonomo,
                timeout=model_timeout(deadline), parent=execution.current())
            owner._execution = control
            owner._stream_text = ''
            owner._interrupted_text = ''
            control.info = {'conversation_id': owner._action_conversation_id,
                            'task_id': owner._desktop_task_id, 'agent_id': owner._agent_id}
            with execution.scope(control), sleep_inhibit.keep_awake():
                result = method(owner, *args, **kwargs)
                turn_returned = True
                return result
        except execution.OperationStopped as exc:
            owner._task_exhausted = True
            owner._stop_status = exc.status
            owner.cancelar_modo_autonomo()
            if hasattr(owner, '_resultado_incompleto'):
                return owner._resultado_incompleto(str(exc))
            if hasattr(owner, '_finalizar_interrupcao'):
                return owner._finalizar_interrupcao(exc.status)
            return owner._finalizar('Task incomplete: the time limit ran out.' if exc.status == 'timeout' else 'Task cancelled.')
        finally:
            try:
                if control is not None:
                    control.closed.set()
                    if control.stopped():
                        # A cancelled or timed-out turn ends its commands now. A turn that
                        # finished normally leaves them running until they end, are
                        # terminated or hit their timeout; later turns can poll them (B75).
                        from tools.process_session import close_sessions
                        close_sessions(control)
                    owner._pending_checks.clear()
                    if not turn_returned and not owner._turn_outcome:
                        owner._save_task_checkpoint('paused', snapshot=True)
            finally:
                owner._permission_level = previous_level
                owner._permission_grants = previous_grants
                owner._envelope = previous_envelope
                owner._task_origin = previous_origin
                owner._auto_approvals = None
                owner._turn_lock.release()


def task_turn(method):
    @functools.wraps(method)
    def run(self, *args, **kwargs):
        return self._runtime_harness.run_turn(self, method, *args, **kwargs)
    return run
