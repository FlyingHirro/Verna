"""Real Chromium checks for condition waits, diagnostics and stable tab identity."""
import json
import base64
import hashlib
import socketserver
import threading
import time
import unittest
from unittest.mock import patch

from tools import browser, execution_control as execution
from tools.browser_diagnostics import diagnostic_url


class FixtureWorker(browser.BrowserWorker):
    @staticmethod
    def _route(route):
        if route.request.url.startswith(('ws://', 'wss://', 'http://127.0.0.1:')):
            route.continue_()
            return
        path = route.request.url.split('?', 1)[0]
        if path.endswith('/missing'):
            route.fulfill(status=503, content_type='text/plain', body='temporarily unavailable')
        elif path.endswith('/failed'):
            route.abort('failed')
        elif path.endswith('/main'):
            route.fulfill(content_type='text/html', body='''<!doctype html><title>Power fixture</title>
<p id="state">Loading fixture</p><button id="change" onclick="this.textContent='Changed'">Change</button>
<script>setTimeout(async()=>{
await fetch('/missing?token=private-query-value');
try {await fetch('/failed?token=private-query-value')} catch {}
document.getElementById('state').textContent='Finished rendering';
history.pushState({},'', '/ready?token=private-query-value');
setTimeout(()=>{throw Error('Fixture script failed')},10);
},150);</script>''')
        else:
            route.fulfill(content_type='text/html', body='<title>Child fixture</title><h1>Child page</h1>')


class BrowserPowerTests(unittest.TestCase):
    def setUp(self):
        guard = patch('tools.browser.validate_public_url', return_value=None)
        guard.start(); self.addCleanup(guard.stop)
        self.worker = FixtureWorker(); self.addCleanup(self.worker.close)
        self.initial = json.loads(self.worker.call({'action': 'open', 'url': 'https://fixture.example/main', 'vision': 'off'}))
        self.session = self.initial['session']

    def call(self, action, **kwargs):
        return json.loads(self.worker.call(dict(action=action, session=self.session, **kwargs)))

    def test_rendered_text_and_url_waits_observe_delayed_spa_completion(self):
        ready = self.call('wait', text='Finished rendering', timeout_ms=3000)
        self.assertIn('Finished rendering', ready['text'])
        outcome = self.call('wait', url_pattern='https://fixture.example/ready*', timeout_ms=1000)
        self.assertNotEqual(outcome.get('status'), 'error', outcome)
        disappeared = self.call('wait', text='Loading fixture', text_absent=True, timeout_ms=1000)
        self.assertNotIn('Loading fixture', disappeared['text'])
        loaded = self.call('wait', load_state='load', timeout_ms=1000)
        self.assertEqual(loaded['ready_state'], 'complete')

    def test_stable_tab_identity_survives_index_changes(self):
        first = self.initial['tab_id']
        second = self.call('new_tab', url='https://fixture.example/child')['tab_id']
        third = self.call('new_tab', url='https://fixture.example/other')['tab_id']
        self.assertEqual(len({first, second, third}), 3)
        closed = self.call('close_tab', tab_id=first)
        self.assertEqual(closed['tabs'][0]['tab_id'], second)
        self.assertEqual(closed['tabs'][0]['tab'], 0)
        selected = self.call('select_tab', tab_id=second)
        self.assertEqual(selected['tab_id'], second)
        self.assertEqual(selected['tab'], 0)
        with self.assertRaisesRegex(ValueError, 'Unknown or closed'):
            self.call('select_tab', tab_id=first)

    def test_network_diagnostics_explain_http_and_transport_failures(self):
        self.call('wait', text='Finished rendering', timeout_ms=3000)
        # Allow the deliberately delayed error event to run.
        self.call('wait', seconds=.05)
        diagnostic = self.call('diagnostics')['network']
        self.assertEqual(diagnostic['main_document']['status'], 200)
        self.assertEqual(diagnostic['inflight_requests'], 0)
        self.assertTrue(any(item.get('status') == 503 for item in diagnostic['recent_failures']))
        self.assertTrue(any(item.get('failure') for item in diagnostic['recent_failures']))
        self.assertTrue(any('Fixture script failed' in error for error in diagnostic['page_errors']))
        self.assertNotIn('private-query-value', json.dumps(diagnostic))
        self.assertLessEqual(len(diagnostic['recent_requests']), 50)

    def test_diagnostics_does_not_expire_element_refs(self):
        self.call('wait', text='Finished rendering', timeout_ms=3000)
        current = self.call('inspect')
        ref = next(control['ref'] for control in current['controls'] if control['id'] == 'change')
        self.call('diagnostics')
        changed = self.call('click', ref=ref)
        self.assertIn('Changed', changed['text'])

    def test_condition_wait_timeout_and_cancellation_are_bounded(self):
        started = time.monotonic()
        failed = self.call('wait', text='Never present', timeout_ms=100)
        self.assertEqual(failed['status'], 'error')
        self.assertFalse(failed['action_performed'])
        self.assertLess(time.monotonic() - started, 2)
        stop = threading.Event(); timer = threading.Timer(.08, stop.set)
        timer.start(); started = time.monotonic()
        try:
            with execution.scope(execution.ExecutionControl(stop)):
                with self.assertRaises(execution.OperationStopped):
                    self.call('wait', url_pattern='https://never.example/*', timeout_ms=30000)
        finally:
            timer.join()
        self.assertLess(time.monotonic() - started, 2)

    def test_conflicting_wait_and_tab_arguments_fail_explicitly(self):
        for arguments in ({'selector': '#state', 'text': 'Finished'},
                          {'text': '', 'timeout_ms': 100},
                          {'text': 'Finished', 'seconds': 1},
                          {'load_state': 'invalid'},
                          {'url_pattern': '*', 'text_absent': True}):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                self.call('wait', **arguments)
        with self.assertRaisesRegex(ValueError, 'never both'):
            self.call('close_tab', tab=0, tab_id=self.initial['tab_id'])
        self.assertEqual(len(self.call('tabs')['tabs']), 1)

    def test_diagnostic_urls_remove_query_fragment_and_credentials(self):
        self.assertEqual(diagnostic_url('https://user:secret@example.com:8443/path?token=secret#private'),
                         'https://example.com:8443/path')
        self.assertEqual(diagnostic_url('https://[::1]:8080/path?key=secret'), 'https://[::1]:8080/path')
        self.assertEqual(diagnostic_url('data:text/plain,secret-body'), 'data:<redacted>')

    def test_websocket_public_forwarding_and_private_destination_blocking(self):
        class Socket:
            def __init__(self, url):
                self.url, self.connected, self.closed = url, False, False
            def connect_to_server(self):
                self.connected = True
            def close(self, **kwargs):
                self.closed = True
                self.close_code = kwargs.get('code')
        public = Socket('wss://updates.example/events?channel=work')
        with patch('tools.browser.validate_public_url', return_value=None) as guard:
            browser.BrowserWorker._route_web_socket(public)
        guard.assert_called_once_with('https://updates.example/events?channel=work')
        self.assertTrue(public.connected)
        self.assertFalse(public.closed)
        private = Socket('ws://127.0.0.1:9876/private')
        with patch('tools.browser.validate_public_url', return_value='Private destination'):
            browser.BrowserWorker._route_web_socket(private)
        self.assertFalse(private.connected)
        self.assertTrue(private.closed)
        self.assertEqual(private.close_code, 1008)
        invalid = Socket('file:///private')
        browser.BrowserWorker._route_web_socket(invalid)
        self.assertFalse(invalid.connected)
        self.assertTrue(invalid.closed)

    def test_real_websocket_messages_are_forwarded_after_destination_validation(self):
        class Echo(socketserver.StreamRequestHandler):
            def handle(self):
                self.connection.settimeout(3)
                request_line = self.rfile.readline()
                if not request_line:
                    return
                headers = {}
                while True:
                    line = self.rfile.readline().strip()
                    if not line:
                        break
                    name, value = line.decode().split(':', 1)
                    headers[name.lower()] = value.strip()
                if 'sec-websocket-key' not in headers:
                    body = b'<title>WebSocket fixture</title><p>Local websocket fixture</p>'
                    self.wfile.write(b'HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: '
                                     + str(len(body)).encode() + b'\r\nConnection: close\r\n\r\n' + body)
                    self.wfile.flush()
                    return
                key = headers['sec-websocket-key'] + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
                accept = base64.b64encode(hashlib.sha1(key.encode()).digest()).decode()
                self.wfile.write(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n'
                                  'Connection: Upgrade\r\nSec-WebSocket-Accept: ' + accept + '\r\n\r\n').encode())
                self.wfile.flush()
                first = self.rfile.read(2)
                length = first[1] & 127
                if length >= 126:
                    raise ValueError('Only a small fixture frame is expected.')
                mask = self.rfile.read(4)
                payload = self.rfile.read(length)
                text = bytes(value ^ mask[index % 4] for index, value in enumerate(payload))
                self.wfile.write(bytes([0x81, len(text)]) + text)
                self.wfile.flush()
        with socketserver.ThreadingTCPServer(('127.0.0.1', 0), Echo) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                self.call('navigate', url='http://127.0.0.1:%d/child' % server.server_address[1])
                outcome = self.call('evaluate', timeout_ms=3000, script='''new Promise((resolve,reject)=>{
                    const socket=new WebSocket('ws://127.0.0.1:%d/events');
                    socket.onopen=()=>socket.send('fixture ping');
                    socket.onmessage=event=>{resolve(event.data);socket.close()};
                    socket.onerror=()=>reject(Error('WebSocket forwarding failed'));
                    setTimeout(()=>reject(Error('WebSocket fixture timed out')),2000);
                })''' % server.server_address[1])
                self.assertEqual(json.loads(outcome['evaluation'])['value'], 'fixture ping')
            finally:
                server.shutdown()
                thread.join(3)

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
