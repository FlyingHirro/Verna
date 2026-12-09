"""Execution ownership, cancellation without new chunks and producer cleanup."""
import contextvars
import threading
import time
import unittest
from unittest.mock import patch

from tools.llamacpp_backend.provider_client import ResponseView as ChatResponse
from App.runtime_harness import RuntimeHarness, StreamSession
from App.verna_core import VernaCore
from tools import execution_control as execution


def chunk(text='', done=False, calls=None):
    return ChatResponse(model='fixture', done=done, done_reason='stop' if done else None,
        message={'role': 'assistant', 'content': text, 'tool_calls': calls})


class Client:
    def __init__(self, generate):
        self.generate = generate
        self.closed = threading.Event()
        self.open_thread = self.close_thread = None
        self.calls = []

    def __enter__(self):
        self.open_thread = threading.get_ident()
        return self

    def __exit__(self, *args):
        self.close_thread = threading.get_ident()
        self.closed.set()

    def chat(self, **payload):
        self.calls.append(payload)
        return self.generate()


class RuntimeHarnessTests(unittest.TestCase):
    def session(self, runtime, client, cancel=None, timeout=3, payload=None):
        return runtime.stream(lambda **kw: client, payload or {'model': 'fixture', 'messages': []},
            timeout, cancel or threading.Event(), 'request-fixture', 'native')

    def test_completed_stream_closes_on_its_owner_thread_and_snapshots_payload(self):
        client = Client(lambda: (x for x in [chunk('Answer', True)]))
        payload = {'model': 'fixture', 'messages': [{'role': 'user', 'content': 'original'}]}
        with self.session(RuntimeHarness(), client, payload=payload) as stream:
            payload['messages'][0]['content'] = 'changed after dispatch'
            self.assertEqual([c.message.content for c in stream], ['Answer'])
            self.assertTrue(stream.finished.is_set())
        self.assertTrue(client.closed.is_set())
        self.assertEqual(client.open_thread, client.close_thread)
        self.assertNotEqual(client.open_thread, threading.get_ident())
        self.assertEqual(client.calls[0]['messages'][0]['content'], 'original')

    def test_cancel_before_first_token_returns_without_waiting_for_stalled_iterator(self):
        entered, release, cancel = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def generate():
            entered.set()
            release.wait(3)
            yield chunk('Must not arrive', True)
        client, runtime = Client(generate), RuntimeHarness()
        def cancel_when_waiting():
            if entered.wait(1):
                cancel.set()
        canceller = threading.Thread(target=cancel_when_waiting)
        canceller.start()
        started = time.monotonic()
        with self.session(runtime, client, cancel) as stream:
            with self.assertRaises(execution.OperationStopped) as stopped:
                next(stream)
            self.assertEqual(stopped.exception.status, 'cancelled')
        self.assertLess(time.monotonic() - started, 1)
        self.assertFalse(stream.finished.is_set())
        # Closing a consumer is not proof the blocked transport terminated.
        with self.assertRaises(execution.OperationStopped):
            with self.session(runtime, client, cancel):
                self.fail('Overlapping model request started')
        release.set()
        self.assertTrue(stream.finished.wait(1))
        stream.worker.join(1)
        canceller.join(1)
        self.assertTrue(client.closed.is_set())
        self.assertTrue(stream.buffer.empty())
        self.assertEqual(client.open_thread, client.close_thread)

    def test_next_request_waits_for_old_transport_cleanup_without_overlap(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def stalled():
            entered.set()
            release.wait(3)
            yield chunk('old', True)
        runtime = RuntimeHarness()
        first = Client(stalled)
        with self.session(runtime, first) as old:
            self.assertTrue(entered.wait(1))
        started, done, errors = threading.Event(), threading.Event(), []
        second = Client(lambda: (x for x in [chunk('new', True)]))
        def new_request():
            started.set()
            try:
                with self.session(runtime, second) as stream:
                    self.assertEqual([x.message.content for x in stream], ['new'])
            except BaseException as exc:
                errors.append(exc)
            finally:
                done.set()
        caller = threading.Thread(target=new_request)
        caller.start()
        self.assertTrue(started.wait(1))
        self.assertFalse(done.wait(.1))
        self.assertIsNone(second.open_thread)
        release.set()
        self.assertTrue(done.wait(1))
        caller.join(1)
        self.assertEqual(errors, [])
        self.assertTrue(first.closed.is_set())
        self.assertTrue(second.closed.is_set())

    def test_deadline_before_first_token_stops_consumer_and_parent_deadline_propagates(self):
        for parent_timeout in (None, .08):
            with self.subTest(parent_timeout=parent_timeout):
                release = threading.Event()
                self.addCleanup(release.set)
                def generate():
                    release.wait(3)
                    yield chunk('Too late', True)
                client = Client(generate)
                control = execution.ExecutionControl(timeout=parent_timeout)
                with execution.scope(control):
                    with self.session(RuntimeHarness(), client, timeout=.08 if parent_timeout is None else 3) as stream:
                        with self.assertRaises(execution.OperationStopped) as stopped:
                            next(stream)
                        self.assertEqual(stopped.exception.status, 'timeout')
                release.set()
                self.assertTrue(stream.finished.wait(1))
                stream.worker.join(1)

    def test_queue_is_bounded_and_close_unblocks_a_full_producer(self):
        full = threading.Event()
        def generate():
            for i in range(10000):
                if i == StreamSession.BUFFER_CHUNKS:
                    full.set()
                yield chunk(str(i))
        client = Client(generate)
        with self.session(RuntimeHarness(), client) as stream:
            self.assertTrue(full.wait(1))
            self.assertLessEqual(stream.buffer.qsize(), StreamSession.BUFFER_CHUNKS)
        self.assertTrue(stream.finished.wait(1))
        self.assertTrue(client.closed.is_set())
        self.assertFalse(stream.worker.is_alive())

    def test_stream_error_preserves_received_chunks_and_is_not_retried(self):
        error = ValueError('fixture transport error')
        def generate():
            yield chunk('Received before failure')
            raise error
        client = Client(generate)
        with self.session(RuntimeHarness(), client) as stream:
            self.assertEqual(next(stream).message.content, 'Received before failure')
            with self.assertRaises(ValueError) as raised:
                next(stream)
            self.assertIs(raised.exception, error)
        self.assertEqual(len(client.calls), 1)
        self.assertTrue(client.closed.is_set())

    def test_context_and_request_metadata_reach_producer_without_leaking_to_consumer(self):
        marker = contextvars.ContextVar('harness_fixture', default='unset')
        marker.set('inherited context')
        seen = []
        def generate():
            seen.append((marker.get(), execution.current().request_id, execution.current().info.copy()))
            yield chunk('Ready', True)
        control = execution.ExecutionControl()
        control.info = {'conversation_id': 42, 'task_id': 'task-fixture'}
        with execution.scope(control):
            with self.session(RuntimeHarness(), Client(generate)) as stream:
                list(stream)
            self.assertIs(execution.current(), control)
        self.assertEqual(seen, [('inherited context', 'request-fixture', control.info)])

    def test_cancelled_core_saves_partial_and_never_dispatches_queued_calls(self):
        release = threading.Event()
        self.addCleanup(release.set)
        def generate():
            yield chunk('Visible partial answer')
            release.wait(3)
            yield chunk(done=True, calls=[{'function': {'name': 'write_file', 'arguments': {'path': 'do-not-write'}}}])
        client = Client(generate)
        core = VernaCore(123, persistir=True)
        def on_text(event):
            if event['kind'] == 'delta':
                core.cancelar_modo_autonomo()
        core._on_texto = on_text
        with patch.object(core, '_preparar_toolkit'), \
             patch('App.verna_core.inference_client', return_value=client) as factory, \
             patch('App.verna_core.conversation_store.adicionar_mensagem') as save, \
             patch('App.verna_core.dispatch') as dispatch:
            answer = core.enviar_mensagem('Explain this')
        self.assertIn('Visible partial answer', answer)
        self.assertIn('Answer stopped', answer)
        self.assertEqual(save.call_args.args, (123, 'assistant', answer))
        self.assertEqual(factory.call_count, 1)
        dispatch.assert_not_called()
        release.set()
        self.assertTrue(core._runtime_harness._active_stream.finished.wait(1))
        self.assertTrue(client.closed.is_set())

    def test_turn_lock_is_released_even_if_configuration_is_invalid(self):
        core = VernaCore(None, persistir=False)
        with patch.dict('os.environ', {'VERNA_TASK_TIMEOUT': 'invalid-timeout'}):
            with self.assertRaises(ValueError):
                core.enviar_mensagem('Do not start')
        self.assertTrue(core._turn_lock.acquire(blocking=False))
        core._turn_lock.release()

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
