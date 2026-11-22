"""MCP client sessions owned by dedicated threads; no server runs at import time."""
import atexit
import asyncio
import concurrent.futures
import json
import os
from pathlib import Path
import queue
import re
import threading
import time
from contextlib import AsyncExitStack
from datetime import timedelta
from urllib.parse import urlsplit

from tools import execution_control

CONFIG_PATH = Path(__file__).resolve().parents[1] / 'config' / 'mcp.json'
_lock = threading.RLock()
_workers = {}


def validate_config(value):
    if not isinstance(value, dict) or set(value) != {'mcpServers'} or not isinstance(value['mcpServers'], dict):
        raise ValueError('Use um objeto JSON com a chave mcpServers.')
    for name, server in value['mcpServers'].items():
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', name) or not isinstance(server, dict):
            raise ValueError('Nome de servidor inválido (use letras, números, _ e -).')
        allowed = {'command', 'args', 'env', 'cwd', 'url', 'headers', 'enabled', 'timeout'}
        if set(server) - allowed:
            raise ValueError(f'{name}: campos desconhecidos: {", ".join(sorted(set(server) - allowed))}')
        if type(server.get('enabled', True)) is not bool:
            raise ValueError(f'{name}: enabled deve ser booleano.')
        if ('command' in server) == ('url' in server):
            raise ValueError(f'{name}: informe command ou url.')
        if 'command' in server:
            if not isinstance(server['command'], str) or not server['command'].strip():
                raise ValueError(f'{name}: command inválido.')
            if not isinstance(server.get('args', []), list) or not all(isinstance(s, str) for s in server.get('args', [])):
                raise ValueError(f'{name}: args deve ser uma lista de strings.')
            if 'cwd' in server and not isinstance(server['cwd'], str):
                raise ValueError(f'{name}: cwd deve ser uma string.')
        else:
            if not isinstance(server['url'], str) or urlsplit(server['url']).scheme not in {'http', 'https'} or not urlsplit(server['url']).hostname:
                raise ValueError(f'{name}: use uma URL HTTP ou HTTPS.')
        for field in ('env', 'headers'):
            data = server.get(field, {})
            if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
                raise ValueError(f'{name}: {field} deve conter strings.')
        timeout = server.get('timeout', 60)
        if type(timeout) not in (int, float) or not 1 <= timeout <= 600:
            raise ValueError(f'{name}: timeout deve estar entre 1 e 600 segundos.')
    return value


def load_config():
    if not CONFIG_PATH.exists():
        return {'mcpServers': {}}
    return validate_config(json.loads(CONFIG_PATH.read_text(encoding='utf-8')))


def save_config(raw):
    value = validate_config(json.loads(raw))
    with _lock:
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        temp = CONFIG_PATH.with_suffix('.json.tmp')
        temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        temp.replace(CONFIG_PATH)
        close_all()
    return {'saved': True, 'servers': list(value['mcpServers'])}


def _expand(value):
    """Only explicit ${VAR} references; never return expanded secrets to the UI."""
    def replace(match):
        if match[1] not in os.environ:
            raise ValueError(f'Variável de ambiente ausente: {match[1]}')
        return os.environ[match[1]]
    return re.sub(r'\$\{([A-Za-z_][A-Za-z0-9_]*)\}', replace, value)


class _Worker:
    def __init__(self, config):
        self.config = config
        self.pending = queue.Queue()
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, name='verna-mcp', daemon=True)
        self.thread.start()

    def _run(self):
        try:
            asyncio.run(self._main())
        except BaseException:
            # Transport errors may contain credentials. Keep details out of model/UI logs.
            pass
        finally:
            self.stop.set()
            while not self.pending.empty():
                _, _, future = self.pending.get_nowait()
                if not future.done():
                    future.set_exception(ConnectionError('Conexão MCP encerrada. Confira o servidor e a configuração.'))

    async def _main(self):
        await self._serve()

    async def _initialize(self, session):
        # Cancel the protocol operation, never its transport-owning task: interrupting
        # the SDK's subprocess teardown can leave a child waiting on Windows.
        task = asyncio.create_task(session.initialize())
        try:
            while not task.done() and not self.stop.is_set():
                await asyncio.sleep(.05)
            if not task.done():
                raise ConnectionError('Conexão MCP interrompida.')
            return await task
        finally:
            if not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    async def _serve(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        from mcp.client.streamable_http import streamable_http_client
        config = self.config
        timeout = config.get('timeout', 60)
        async with AsyncExitStack() as stack:
            async with asyncio.timeout(timeout):
                if 'command' in config:
                    params = StdioServerParameters(command=_expand(config['command']),
                        args=[_expand(x) for x in config.get('args', [])],
                        env={k: _expand(v) for k, v in config.get('env', {}).items()},
                        cwd=_expand(config['cwd']) if config.get('cwd') else None)
                    # Server stderr can contain secrets; don't forward it to the conversation.
                    errlog = stack.enter_context(open(os.devnull, 'w'))
                    streams = await stack.enter_async_context(stdio_client(params, errlog=errlog))
                else:
                    import httpx
                    client = await stack.enter_async_context(httpx.AsyncClient(
                        headers={k: _expand(v) for k, v in config.get('headers', {}).items()},
                        timeout=httpx.Timeout(timeout), follow_redirects=False))
                    streams = await stack.enter_async_context(streamable_http_client(_expand(config['url']), http_client=client))
                session = await stack.enter_async_context(ClientSession(streams[0], streams[1],
                    read_timeout_seconds=timedelta(seconds=timeout)))
                await self._initialize(session)
            while not self.stop.is_set():
                try:
                    action, args, future = self.pending.get_nowait()
                except queue.Empty:
                    await asyncio.sleep(.05)
                    continue
                if future.cancelled():
                    continue
                task = asyncio.create_task(self._request(session, action, args))
                try:
                    deadline = time.monotonic() + timeout
                    while not task.done():
                        if future.cancelled() or self.stop.is_set() or time.monotonic() >= deadline:
                            task.cancel()
                            break
                        await asyncio.sleep(.05)
                    result = await task
                    if not future.done():
                        future.set_result(result)
                except asyncio.CancelledError:
                    task.cancel()
                    try:
                        await task
                    except BaseException:
                        pass
                    if not future.done():
                        future.set_exception(TimeoutError('Operação MCP interrompida ou expirada.'))
                except Exception:
                    if not future.done():
                        future.set_exception(ConnectionError('Falha na operação MCP. Confira o servidor e a configuração.'))

    async def _request(self, session, action, args):
        if action == 'list_tools':
            result, cursor, seen = [], None, set()
            for _ in range(100):
                page = await session.list_tools(cursor=cursor)
                result.extend(t.model_dump(mode='json', by_alias=True, exclude_none=True) for t in page.tools)
                cursor = page.nextCursor
                if not cursor:
                    return {'tools': result}
                if cursor in seen:
                    raise ValueError('Cursor MCP repetido.')
                seen.add(cursor)
            raise ValueError('Limite de páginas MCP excedido.')
        result = await session.call_tool(args['tool'], arguments=args.get('arguments', {}))
        data = result.model_dump(mode='json', by_alias=True, exclude_none=True)
        if result.isError:
            return {'status': 'error', 'error': 'O servidor MCP retornou um erro.', 'result': data}
        return data

    def request(self, action, args):
        future = concurrent.futures.Future()
        self.pending.put((action, args, future))
        deadline = time.monotonic() + self.config.get('timeout', 60)
        try:
            while True:
                execution_control.check()
                try:
                    return future.result(timeout=.05)
                except concurrent.futures.TimeoutError:
                    if future.done():
                        raise
                    if time.monotonic() >= deadline:
                        raise TimeoutError('Tempo limite MCP excedido; a chamada não será repetida automaticamente.')
                    if self.stop.is_set():
                        raise ConnectionError('Conexão MCP encerrada. Confira o servidor e a configuração.')
        finally:
            if not future.done():
                future.cancel()


def request(server, action, args):
    try:
        import mcp  # noqa: F401
    except ImportError:
        raise RuntimeError('Instale o suporte MCP: python -m pip install -r requirements-mcp.txt') from None
    config = load_config()['mcpServers'].get(server)
    if not config or not config.get('enabled', True):
        raise ValueError('Servidor MCP inexistente ou desativado.')
    with _lock:
        worker = _workers.get(server)
        if worker is None or worker.stop.is_set() or worker.config != config:
            if worker:
                worker.stop.set()
            worker = _workers[server] = _Worker(config)
    return worker.request(action, args)


def close_all():
    with _lock:
        workers = list(_workers.values())
        for worker in workers:
            worker.stop.set()
        _workers.clear()
    deadline = time.monotonic() + 8
    for worker in workers:
        worker.thread.join(timeout=max(0, deadline - time.monotonic()))


atexit.register(close_all)
