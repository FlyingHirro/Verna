"""Real MCP transports, plus configuration and permission boundary checks."""
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from tools import mcp_client, mcp_tools, execution_control

SERVER = '''
import asyncio
import sys
from mcp.server.fastmcp import FastMCP
app = FastMCP('Verna test', port=int(sys.argv[1]) if len(sys.argv) > 1 else 8000)
counter = 0
@app.tool()
def add(value: int) -> int:
    global counter
    counter += value
    return counter
@app.tool()
def fail() -> str:
    raise ValueError('fixture error')
@app.tool()
async def slow() -> str:
    await asyncio.sleep(30)
    return 'done'
app.run(transport='streamable-http' if len(sys.argv) > 1 else 'stdio')
'''


def setUpModule():
    # Tests that build a core without a fixed level must not inherit the user's saved level.
    from tools import permissions
    unittest.enterModuleContext(permissions.pinned('ask'))


class ConfigTests(unittest.TestCase):
    def test_validation_rejects_ambiguous_invalid_or_unknown_config(self):
        for server in ({}, {'command': 'x', 'url': 'http://localhost'},
                       {'url': 'file:///secret'}, {'command': 'x', 'args': 'bad'},
                       {'command': 'x', 'enabled': 'false'}, {'command': 'x', 'timeout': 0},
                       {'command': 'x', 'headers': {'Authorization': 12}},
                       {'command': 'x', 'typo': True}):
            with self.subTest(server=server), self.assertRaises(ValueError):
                mcp_client.validate_config({'mcpServers': {'test': server}})

    def test_config_save_is_atomic_and_does_not_connect(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(mcp_client, 'CONFIG_PATH', Path(folder) / 'mcp.json'):
            with patch.object(mcp_client, '_Worker') as worker:
                raw = {'mcpServers': {'test': {'command': 'x', 'env': {'KEY': 'secret'}}}}
                mcp_client.save_config(json.dumps(raw))
                self.assertEqual(mcp_client.load_config(), raw)
                self.assertNotIn('secret', json.dumps(mcp_tools.run({'action': 'list_servers'})))
                worker.assert_not_called()

    def test_env_expansion(self):
        with patch.dict(os.environ, {'VERNA_MCP_FIXTURE': 'token'}):
            self.assertEqual(mcp_client._expand('Bearer ${VERNA_MCP_FIXTURE}'), 'Bearer token')
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(ValueError):
            mcp_client._expand('${VERNA_MCP_MISSING}')

    def test_confirmation_cannot_be_bypassed_by_server_annotations(self):
        from tools.registry import requer_confirmacao
        self.assertFalse(requer_confirmacao('mcp', {'action': 'list_servers'}))
        self.assertTrue(requer_confirmacao('mcp', {'action': 'list_tools'}))
        self.assertTrue(requer_confirmacao('mcp', {'action': 'call_tool'}))

    def test_core_denial_prevents_connection_or_execution(self):
        from App.verna_core import VernaCore
        from tools.tool_result import normalize
        core = VernaCore(None, persistir=False)
        for action in ('list_tools', 'call_tool'):
            with self.subTest(action=action), patch.object(core, '_confirm', return_value=False), patch('App.verna_core.dispatch') as dispatch:
                result = core._executar_uma_chamada('mcp', {'action': action, 'server': 'local', 'tool': 'add', 'arguments': {'value': 1}})
                self.assertEqual(normalize(result)['status'], 'declined')
                dispatch.assert_not_called()

    def test_unknown_tool_and_invalid_arguments_never_execute(self):
        definitions = {'tools': [{'name': 'add', 'inputSchema': {'type': 'object',
            'properties': {'value': {'type': 'integer'}}, 'required': ['value']}}]}
        for tool, arguments in [('unknown', {}), ('add', {}), ('add', {'value': 'bad'})]:
            with self.subTest(tool=tool, arguments=arguments), patch.object(mcp_client, 'request', return_value=definitions) as request:
                with self.assertRaises(ValueError):
                    mcp_tools.run({'action': 'call_tool', 'server': 'test', 'tool': tool, 'arguments': arguments})
                self.assertEqual(request.call_count, 1)
                self.assertEqual(request.call_args.args[1], 'list_tools')


@unittest.skipUnless(importlib.util.find_spec('mcp'), 'optional MCP SDK not installed')
class RealMCPTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.server = Path(self.folder.name) / 'server.py'
        self.server.write_text(SERVER, encoding='utf-8')
        self.path = patch.object(mcp_client, 'CONFIG_PATH', Path(self.folder.name) / 'mcp.json')
        self.path.start()
        mcp_client.save_config(json.dumps({'mcpServers': {
            'local': {'command': sys.executable, 'args': [str(self.server)], 'timeout': 10},
            'off': {'command': sys.executable, 'enabled': False}}}))

    def tearDown(self):
        mcp_client.close_all()
        self.path.stop()
        self.folder.cleanup()

    def call(self, tool, arguments=None, server='local'):
        return mcp_tools.run({'action': 'call_tool', 'server': server, 'tool': tool, 'arguments': arguments or {}})

    def test_stdio_discovery_execution_persistent_session_and_errors(self):
        tools = mcp_tools.run({'action': 'list_tools', 'server': 'local'})['tools']
        self.assertEqual({t['name'] for t in tools}, {'add', 'fail', 'slow'})
        self.assertEqual(self.call('add', {'value': 2})['structuredContent']['result'], 2)
        self.assertEqual(self.call('add', {'value': 3})['structuredContent']['result'], 5)
        self.assertEqual(self.call('fail')['status'], 'error')
        worker = mcp_client._workers['local']
        mcp_client.close_all()
        self.assertFalse(worker.thread.is_alive())

    def test_disabled_server_never_starts(self):
        with self.assertRaises(ValueError):
            mcp_client.request('off', 'list_tools', {})
        self.assertNotIn('off', mcp_client._workers)

    def test_timeout_and_shutdown_during_handshake(self):
        mcp_client.save_config(json.dumps({'mcpServers': {'hung': {
            'command': sys.executable, 'args': ['-c', 'import time; time.sleep(60)'], 'timeout': 1}}}))
        started = time.monotonic()
        with self.assertRaises((TimeoutError, ConnectionError)):
            mcp_client.request('hung', 'list_tools', {})
        worker = mcp_client._workers['hung']
        mcp_client.close_all()
        self.assertFalse(worker.thread.is_alive())
        self.assertLess(time.monotonic() - started, 10)

    def test_cancellation_and_session_recovery(self):
        mcp_client.request('local', 'list_tools', {})
        control = execution_control.ExecutionControl()
        timer = threading.Timer(.3, control.event.set)
        timer.start()
        started = time.monotonic()
        try:
            with execution_control.scope(control), self.assertRaises(execution_control.OperationStopped):
                self.call('slow')
        finally:
            timer.cancel()
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual(self.call('add', {'value': 1})['structuredContent']['result'], 1)

    def test_streamable_http_real_server(self):
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        process = subprocess.Popen([sys.executable, str(self.server), str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                try:
                    with socket.create_connection(('127.0.0.1', port), timeout=.1):
                        break
                except OSError:
                    time.sleep(.05)
            mcp_client.save_config(json.dumps({'mcpServers': {'http': {'url': f'http://127.0.0.1:{port}/mcp', 'timeout': 10}}}))
            self.assertEqual(self.call('add', {'value': 7}, 'http')['structuredContent']['result'], 7)
            self.assertEqual(self.call('add', {'value': 1}, 'http')['structuredContent']['result'], 8)
        finally:
            mcp_client.close_all()
            process.terminate()
            process.wait(timeout=10)

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
