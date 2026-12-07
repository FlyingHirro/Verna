"""Streamed desktop UI events are batched, ordered and merged per request."""
import importlib.util
import json
import threading
import unittest

_HAS_WEBVIEW = importlib.util.find_spec('webview') is not None
if _HAS_WEBVIEW:
    from App.verna_ui_bridge import UiPump
else:
    UiPump = None


class FakeWindow:
    def __init__(self):
        self.scripts = []
        self.sent = threading.Event()

    def run_js(self, script):
        self.scripts.append(script)
        self.sent.set()


@unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
class UiPumpTests(unittest.TestCase):
    def test_many_deltas_become_one_call_in_order(self):
        window = FakeWindow()
        pump = UiPump(lambda: window)
        event = {'kind': 'delta', 'request_id': 'r', 'conversation_id': 1, 'ui_request_id': 'u'}
        pump.push('onTexto', {**event, 'kind': 'reset', 'text': ''})
        for token in ('Ol', 'á ', 'mundo'):
            pump.push('onTexto', {**event, 'text': token})
        pump.push('onPensamento', {'texto': 'a', 'conversation_id': 1})
        pump.push('onPensamento', {'texto': 'b', 'conversation_id': 1})
        pump.push('onTexto', {**event, 'request_id': 'other', 'text': '!'})
        pump.flush()
        self.assertEqual(len(window.scripts), 1)
        calls = [part.split('(', 1) for part in window.scripts[0].split(';') if part.startswith('try{')]
        methods = [name.removeprefix('try{window.vernaUI.') for name, _ in calls]
        self.assertEqual(methods, ['onTexto', 'onTexto', 'onPensamento', 'onTexto'])
        payloads = [json.loads(args.rsplit(')}catch', 1)[0]) for _, args in calls]
        self.assertEqual(payloads[1]['text'], 'Olá mundo')
        self.assertEqual(payloads[2]['texto'], 'ab')
        self.assertEqual(payloads[3]['text'], '!')

    def test_background_thread_flushes_without_an_explicit_call(self):
        window = FakeWindow()
        pump = UiPump(lambda: window)
        pump.push('onProgressoAutonomo', {'texto': 'step'})
        self.assertTrue(window.sent.wait(2))


if __name__ == '__main__':
    unittest.main()
