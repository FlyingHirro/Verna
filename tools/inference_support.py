"""Measured local inference clients shared by chat, vision and embeddings."""
import httpx
import threading
import time
import uuid
import json
from contextlib import contextmanager

from tools import execution_control as execution, inference_telemetry, inference_queue

INFERENCE_ERRORS = (httpx.HTTPError, ConnectionError, ValueError)


def inference_client(timeout=120, connect_timeout=10, queue_priority=None, **kwargs):
    """Create a scoped client; callers close it with a with statement.

    queue_priority None lets inference_queue rank the request: the owning
    conversation's turn first, agents and helpers after (aging into parity).
    """
    control = execution.ExecutionControl(timeout=timeout, parent=execution.current())
    remaining = control.remaining(timeout)
    request_timeout = httpx.Timeout(remaining, connect=min(connect_timeout, remaining))
    from tools import inference_backend
    client = inference_backend.create_client(timeout=request_timeout, client_kwargs=kwargs)
    return MeasuredClient(client, control, queue_priority=queue_priority)


@contextmanager
def _no_queue():
    yield 0


class MeasuredClient:
    def __init__(self, client, control, queue_priority=None):
        self.client, self.control = client, control
        self.queue_priority = queue_priority
        self.stop = threading.Event()

    def __enter__(self):
        self.client.__enter__()
        def monitor():
            while not self.stop.wait(.05):
                try:
                    self.control.check()
                except execution.OperationStopped:
                    self.client._client.close()
                    return
        self.monitor = threading.Thread(target=monitor, daemon=True, name='verna-inference-deadline')
        self.monitor.start()
        return self

    def __exit__(self, *args):
        self.stop.set()
        self.monitor.join(timeout=.2)
        return self.client.__exit__(*args)

    def __getattr__(self, name):
        target = getattr(self.client, name)
        if name not in {'chat', 'embed', 'show', 'generate'}:
            return target
        def request(*args, **kwargs):
            from tools import inference_backend
            entry = {'request_id': uuid.uuid4().hex, 'backend': inference_backend.name(),
                     'method': name, 'model': kwargs.get('model') or (args[0] if args else None),
                     'started': time.time(), 'status': 'running', 'stream': bool(kwargs.get('stream'))}
            configured=getattr(self.client,'config',{})
            if name=='chat' and isinstance(configured,dict):
                from tools.llamacpp_backend.settings import chat_profile
                entry['model']=chat_profile(configured).get('alias',entry['model'])
            owner = execution.current()
            entry.update(getattr(owner, 'info', {}))
            entry['request_id'] = getattr(owner, 'request_id', None) or entry['request_id']
            entry['protocol'] = getattr(owner, 'protocol', 'native')
            entry['tool_count'] = len(kwargs.get('tools') or [])
            entry['message_chars'] = len(json.dumps(kwargs.get('messages') or [], ensure_ascii=False, default=str))
            entry['schema_chars'] = len(json.dumps(kwargs.get('tools') or kwargs.get('format') or {}, ensure_ascii=False, default=str))
            entry['input_tokens_estimate'] = (entry['message_chars'] + entry['schema_chars'] + 3) // 4
            entry['token_estimate_method'] = 'chars/4 heuristic; actual prompt_eval_count is authoritative'
            entry['options'] = {k: v for k, v in (kwargs.get('options') or {}).items()
                                if k in {'num_ctx', 'num_predict', 'temperature', 'draft_num_predict'}}
            entry['think'] = kwargs.get('think')
            entry.update(content_chars=0, thinking_chars=0, tool_calls=0)
            started = time.monotonic()
            def observe(response):
                body = response.model_dump(exclude_none=True)
                for key in ('done_reason', 'total_duration', 'load_duration', 'prompt_eval_duration', 'eval_duration', 'prompt_eval_count', 'eval_count', 'context_window', 'prompt_cached_tokens', 'prompt_processed_tokens'):
                    if key in body:
                        entry[key] = body[key]
                msg = body.get('message') or {}
                entry['content_chars'] += len(msg.get('content') or '')
                entry['thinking_chars'] += len(msg.get('thinking') or '')
                entry['tool_calls'] += len(msg.get('tool_calls') or [])
                if 'first_token_ms' not in entry and (msg.get('content') or msg.get('thinking') or msg.get('tool_calls') or body.get('response')):
                    entry['first_token_ms'] = round((time.monotonic() - started) * 1000, 2)
                return response
            def finish():
                if (name == 'chat' and entry['status'] == 'ok'
                        and not entry['content_chars'] and not entry['tool_calls']):
                    entry['status'] = 'empty'
                try:
                    self.control.check()
                except execution.OperationStopped as exc:
                    entry['status'] = exc.status
                entry['duration_ms'] = round((time.monotonic() - started) * 1000, 2)
                if entry.get('eval_duration', 0) > 0 and 'eval_count' in entry:
                    entry['tokens_per_second'] = entry['eval_count'] * 1e9 / entry['eval_duration']
                inference_telemetry.record(entry)
            if kwargs.get('stream'):
                def iterate():
                    stream = None
                    try:
                        with execution.scope(self.control), inference_queue.slot(priority=self.queue_priority) as queue_ms:
                            entry['queue_ms'] = queue_ms
                            stream = target(*args, **kwargs)
                            for response in stream:
                                self.control.check()
                                yield observe(response)
                            entry['status'] = 'ok' if entry.get('done_reason') else 'incomplete'
                    except execution.OperationStopped as exc:
                        entry['status'] = exc.status
                        raise
                    except GeneratorExit:
                        entry['status'] = 'cancelled'
                        raise
                    except Exception as exc:
                        entry.update(status='timeout' if isinstance(exc, httpx.TimeoutException) else 'error', error_type=type(exc).__name__)
                        self.control.check()
                        raise
                    finally:
                        try:
                            if stream is not None:
                                stream.close()
                        finally:
                            finish()
                return iterate()
            # Embeddings run on their own CPU runtime; waiting behind a long chat
            # generation in the GPU queue only made memory search time out.
            gate = _no_queue() if name == 'embed' else inference_queue.slot(priority=self.queue_priority)
            try:
                with execution.scope(self.control), gate as queue_ms:
                    entry['queue_ms'] = queue_ms
                    response = observe(target(*args, **kwargs))
                    self.control.check()
                    entry['status'] = 'ok'
                    return response
            except execution.OperationStopped as exc:
                entry['status'] = exc.status
                raise
            except Exception as exc:
                entry.update(status='timeout' if isinstance(exc, httpx.TimeoutException) else 'error', error_type=type(exc).__name__)
                self.control.check()
                raise
            finally:
                finish()
        return request


# Verna's own default level, ahead of the model's: some presets default to their deepest
# level (Qwen4 35B: xhigh), which spent minutes thinking over one-line edits on every turn.
PREFERRED_THINKING = ('medium', 'high')


def default_thinking(values, model_default):
    """The level used when the person has not picked one the model offers."""
    return next((level for level in PREFERRED_THINKING if level in values), model_default)


def backend_thinking_options(model):
    from tools.inference_backend import metadata
    info = metadata(model)
    values = info['thinking_values']
    default = default_thinking(values, info.get('thinking_default', True))
    labels = {False: ('desligado', 'Desligado'), True: ('ligado', 'Ligado'),
              'low': ('baixo', 'Baixo'), 'medium': ('medio', 'Médio'),
              'high': ('alto', 'Alto'), 'xhigh': ('muito_alto', 'Muito alto'), 'max': ('maximo', 'Máximo')}
    return [{'value': labels[value][0], 'label': labels[value][1] + (' (padrão)' if value == default else ''),
             'default': value == default} for value in values if value in labels]
