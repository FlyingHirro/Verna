"""SPA rendering with routed network requests on the actual worker thread."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch
from tools import browser, execution_control as execution
from tools.url_guard import validate_public_url


class FixtureWorker(browser.BrowserWorker):
    @staticmethod
    def _route(route):
        url=route.request.url
        if url.endswith('/api'):
            route.fulfill(content_type='application/json',body='{"ready":true}')
        elif url.endswith('/aria'):
            route.fulfill(content_type='text/html',body='''<html><body>
<div role="combobox" aria-label="Dia" tabindex="0" style="width:80px;height:32px;background:gray"
 onclick="document.getElementById('choices').hidden=false"><span></span></div>
<div id="choices" hidden><div role="option">15</div></div>
</body></html>''')
        elif url.endswith('/keyboard'):
            route.fulfill(content_type='text/html',body='''<html><body>
<div role="combobox" aria-label="Dia" tabindex="0" style="position:absolute;width:0;height:0"
 onkeydown="if(event.key==='ArrowDown')document.getElementById('choices').hidden=false"></div>
<div id="choices" hidden><div role="option">15</div></div><p>Date of birth</p>
</body></html>''')
        elif url.endswith('/empty'):
            route.fulfill(content_type='text/html',body='<html><head><title>Empty fixture</title></head><body></body></html>')
        elif url.endswith('/values'):
            route.fulfill(content_type='text/html',body='<input name="email"><input name="password" type="password"><input name="otp" value="654321">')
        elif url.endswith('/active'):
            route.fulfill(content_type='text/html',body='''<div id="day" role="combobox" aria-label="Day" tabindex="0" aria-expanded="false"
onkeydown="this.setAttribute('aria-expanded','true');this.setAttribute('aria-activedescendant','day22');document.getElementById('day22').setAttribute('aria-selected','true')">Day</div>
<div id="day22" role="option" aria-selected="false">22</div>''')
        else:
            # Nonempty loading UI avoids an implicit readiness wait. Fetch is
            # dispatched later and requires the worker's route callback.
            route.fulfill(content_type='text/html',body='''<html><head><title>SPA fixture</title></head>
<body><p>Loading</p><script>
setTimeout(async()=>{await fetch('/api');document.body.innerHTML='<label>Email<input name="email" type="email"></label><div role="combobox" aria-label="Month"></div><input hidden name="hidden"><button>Create account</button>';},150);
</script></body></html>''')


class BrowserLocalPreviewTests(unittest.TestCase):
    def test_open_renders_and_captures_a_local_scene(self):
        class SceneServer(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == '/tower.js':
                    media_type = 'text/javascript'
                    body = b"document.querySelector('canvas').getContext('2d').fillRect(10, 10, 40, 120); document.title = 'Rendered tower';"
                else:
                    media_type = 'text/html'
                    body = b'<title>Loading</title><canvas></canvas><script src="/tower.js"></script>'
                self.send_response(200)
                self.send_header('Content-Type', media_type)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        worker = browser.BrowserWorker()
        self.addCleanup(worker.close)
        with ThreadingHTTPServer(('127.0.0.1', 0), SceneServer) as server, TemporaryDirectory() as folder:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                url = f'http://127.0.0.1:{server.server_port}/tower.html'
                opened = json.loads(worker.call({'action': 'open', 'url': url, 'vision': 'off'}))
                self.assertEqual(opened['title'], 'Rendered tower')
                path = Path(folder, 'tower.png')
                worker.call({'action': 'screenshot', 'session': opened['session'], 'path': str(path)})
                self.assertTrue(path.read_bytes().startswith(b'\x89PNG\r\n\x1a\n'))
                self.assertIsNotNone(validate_public_url(url))
            finally:
                server.shutdown()
                thread.join()


class BrowserSpaTests(unittest.TestCase):
    def setUp(self):
        self.guard=patch('tools.browser.validate_public_url',return_value=None)
        self.guard.start();self.addCleanup(self.guard.stop)
        self.worker=FixtureWorker();self.addCleanup(self.worker.close)

    def open(self,suffix='spa'):
        return json.loads(self.worker.call({'action':'open','url':'https://fixture.example/'+suffix,'vision':'off'}))

    def test_explicit_wait_allows_spa_routes_to_complete(self):
        initial=self.open()
        result=json.loads(self.worker.call({'action':'wait','session':initial['session'],'seconds':.5}))
        self.assertIn('email',[c.get('name') for c in result['controls']])
        self.assertNotIn('hidden',[c.get('name') for c in result['controls']])
        self.assertTrue(any(c.get('role')=='combobox' for c in result['controls']))
        self.assertIn('Create account',result['text'])
        self.assertEqual(result['inspection_state'],'content')

    def test_idle_worker_pumps_routes_between_model_calls(self):
        initial=self.open()
        # No browser command is submitted during this interval.
        time.sleep(.6)
        result=json.loads(self.worker.call({'action':'inspect','session':initial['session']}))
        self.assertIn('email',[c.get('name') for c in result['controls']])

    def test_fill_reports_current_value_without_exposing_password_or_otp(self):
        initial=self.open('values');session=initial['session']
        self.worker.call({'action':'type','session':session,'selector':'input[name="email"]','text':'verna@example.com'})
        result=json.loads(self.worker.call({'action':'type','session':session,'selector':'input[name="password"]','text':'fixture-secret-value'}))
        controls={c['name']:c for c in result['controls']}
        self.assertEqual(controls['email']['value'],'verna@example.com')
        self.assertTrue(controls['email']['value_present'])
        for name in ('password','otp'):
            self.assertIsNone(controls[name]['value'])
            self.assertTrue(controls[name]['value_present'])
        self.assertNotIn('fixture-secret-value',json.dumps(result))
        self.assertNotIn('654321',json.dumps(result))

    def test_missing_session_error_supplies_existing_id_for_recovery(self):
        initial=self.open('values')
        with self.assertRaises(ValueError) as caught:
            self.worker.call({'action':'inspect'})
        self.assertIn(initial['session'],str(caught.exception))
        self.assertIn('do not open another',str(caught.exception))
        recovered=json.loads(self.worker.call({'action':'inspect','session':initial['session']}))
        self.assertEqual(recovered['session'],initial['session'])

    def test_keyboard_inspection_reports_focus_and_active_option(self):
        initial=self.open('active')
        result=json.loads(self.worker.call({'action':'press','session':initial['session'],'selector':'#day','key':'ArrowDown'}))
        controls={c['id']:c for c in result['controls']}
        self.assertTrue(controls['day']['focused'])
        self.assertEqual(controls['day']['expanded'],'true')
        self.assertEqual(controls['day']['active_descendant'],'day22')
        self.assertEqual(controls['day22']['selected'],'true')

    def test_empty_page_reports_qualified_diagnostic_instead_of_inventing_controls(self):
        result=self.open('empty')
        self.assertEqual(result['text'],'');self.assertEqual(result['controls'],[])
        self.assertEqual(result['inspection_state'],'empty')
        self.assertIn('may still be loading',result['notice'])
        self.assertIn(result['ready_state'],('interactive','complete'))

    def test_wait_remains_cancellable(self):
        initial=self.open();stop=threading.Event()
        timer=threading.Timer(.1,stop.set);timer.start()
        started=time.monotonic()
        try:
            with execution.scope(execution.ExecutionControl(stop)):
                with self.assertRaises(execution.OperationStopped):
                    self.worker.call({'action':'wait','session':initial['session'],'seconds':30})
        finally:timer.join()
        self.assertLess(time.monotonic()-started,2)

    def test_production_route_still_blocks_private_destinations(self):
        class Route:
            request=type('Request',(),{'url':'http://127.0.0.1/private'})()
            def abort(self):self.blocked=True
            def continue_(self):raise AssertionError('Private request was allowed')
        route=Route()
        with patch('tools.browser.validate_public_url',return_value='Private IP'):
            browser.BrowserWorker._route(route)
        self.assertTrue(route.blocked)

    def test_aria_label_is_distinct_from_inner_text_and_supplies_working_selector(self):
        result=self.open('aria');session=result['session']
        day=next(c for c in result['controls'] if c.get('role')=='combobox')
        self.assertEqual(day['text'],'Dia');self.assertEqual(day['inner_text'],'')
        self.assertEqual(day['aria_label'],'Dia');self.assertEqual(day['text_source'],'aria_label')
        self.assertEqual(day['selector'],'div[role="combobox"][aria-label="Dia"]')
        failed=json.loads(self.worker.call({'action':'click','session':session,'selector':'div[role="combobox"]:has-text("Dia")','timeout_ms':100}))
        self.assertEqual(failed['status'],'error');self.assertEqual(failed['matched_elements'],0)
        self.assertFalse(failed['action_performed']);self.assertIn('aria-label',failed['hint'])
        self.worker.call({'action':'wait','session':session,'selector':day['selector']})
        clicked=json.loads(self.worker.call({'action':'click','session':session,'selector':day['selector']}))
        self.assertTrue(any(c.get('role')=='option' and c['text']=='15' for c in clicked['controls']))

    def test_zero_area_combobox_can_be_used_by_keyboard_without_forced_click(self):
        result=self.open('keyboard');session=result['session']
        day=next(c for c in result['controls'] if c.get('role')=='combobox')
        self.assertFalse(day['has_click_area']);self.assertTrue(day['keyboard_focusable'])
        self.assertIn('ArrowDown',day['interaction_hint'])
        failed=json.loads(self.worker.call({'action':'click','session':session,'selector':day['selector'],'timeout_ms':100}))
        self.assertEqual(failed['matched_elements'],1)
        self.assertEqual(failed['target']['width'],0)
        self.assertIn('ArrowDown',failed['hint'])
        opened=json.loads(self.worker.call({'action':'press','session':session,'selector':day['selector'],'key':'ArrowDown'}))
        self.assertTrue(any(c.get('role')=='option' and c['text']=='15' for c in opened['controls']))


if __name__=='__main__':unittest.main()

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())
