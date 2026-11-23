"""Behavioral checks against real Chromium, with deterministic routed web pages."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import browser, execution_control as execution, registry, tool_result


HTML = '''<!doctype html><html><head><title>Browser laboratory</title></head><body>
<h1>Browser laboratory</h1><p id="result">Waiting</p>
<button onclick="document.querySelector('#result').textContent='First chosen'">Duplicate</button>
<button onclick="document.querySelector('#result').textContent='Second chosen'">Duplicate</button>
<label>Email address <input name="email" placeholder="Your email"></label>
<label for="country">Country</label><select id="country" name="country"><option value="br">Brazil</option><option value="pt">Portugal</option></select>
<label><input name="agree" type="checkbox">I agree</label>
<button id="remove" onclick="this.remove()">Remove me</button>
<button id="confirm" onclick="document.querySelector('#result').textContent=confirm('Continue?')?'Accepted':'Dismissed'">Confirm</button>
<button id="prompt" onclick="document.querySelector('#result').textContent=prompt('Your name?')||'No name'">Prompt</button>
<button id="popup" onclick="window.open('/child','_blank')">Open child</button>
<button data-testid="hover" onmouseover="document.querySelector('#result').textContent='Hovered'">Hover target</button>
<div id="host"></div><iframe title="Child" src="/child"></iframe>
<div id="scroller" tabindex="0" style="height:100px;overflow:auto"><div style="height:1000px">Scrollable panel</div></div>
<p>''' + 'Long article text. '*900 + '''</p><p>Needle near the end</p>
<script>document.querySelector('#host').attachShadow({mode:'open'}).innerHTML=
`<h2>Shadow heading</h2><button onclick="this.textContent='Shadow done'">Shadow action</button>`;</script>
</body></html>'''


class FixtureWorker(browser.BrowserWorker):
    @staticmethod
    def _route(route):
        if route.request.url.endswith('/child'):
            route.fulfill(content_type='text/html', body='''<h2>Inside frame</h2><label>Frame input <input name="child"></label>
<button onclick="this.textContent='Frame done'">Frame action</button>''')
        else:
            route.fulfill(content_type='text/html', body=HTML)


class BrowserActionsTests(unittest.TestCase):
    def setUp(self):
        guard = patch('tools.browser.validate_public_url', return_value=None)
        guard.start()
        self.addCleanup(guard.stop)
        self.worker = FixtureWorker()
        self.addCleanup(self.worker.close)
        self.initial = json.loads(self.worker.call({'action':'open','url':'https://fixture.example/main','vision':'off'}))
        self.session = self.initial['session']

    def call(self, action, **kwargs):
        return json.loads(self.worker.call(dict(action=action, session=self.session, **kwargs)))

    def test_refs_disambiguate_identical_buttons_and_expire_on_snapshot(self):
        duplicates = [c for c in self.initial['controls'] if c['text']=='Duplicate']
        self.assertEqual(len(duplicates), 2)
        old_ref = duplicates[0]['ref']
        chosen = self.call('click', ref=duplicates[1]['ref'])
        self.assertIn('Second chosen', chosen['text'])
        self.assertTrue(chosen['action_performed'])
        expired = self.call('click', ref=old_ref)
        self.assertEqual(expired['status'], 'error')
        self.assertFalse(expired['action_performed'])
        self.assertIn('expired', expired['error'])

    def test_ambiguous_semantic_locator_does_not_click(self):
        failed = self.call('click', role='button', name='Duplicate')
        self.assertEqual(failed['status'], 'error')
        self.assertFalse(failed['action_performed'])
        self.assertIn('Ambiguous', failed['error'])
        self.assertIn('Waiting', self.call('inspect')['text'])

    def test_removed_node_is_rejected_even_before_another_snapshot(self):
        ref = next(c['ref'] for c in self.initial['controls'] if c['id']=='remove')
        self.call('evaluate', script="document.querySelector('#remove').remove()")
        failed = self.call('click', ref=ref)
        self.assertIn('Stale ref', failed['error'])
        self.assertFalse(failed['action_performed'])

    def test_shadow_and_iframe_refs_reach_exact_observed_node(self):
        self.call('wait', seconds=.1)
        observed = self.call('inspect')
        shadow = next(c for c in observed['controls'] if c['text']=='Shadow action')
        self.assertTrue(shadow['shadow_root'])
        observed = self.call('click', ref=shadow['ref'])
        self.assertIn('Shadow done', [c['text'] for c in observed['controls']])
        child = next(c for c in observed['controls'] if c['text']=='Frame action')
        self.assertGreater(child['frame'], 0)
        observed = self.call('click', ref=child['ref'])
        self.assertIn('Frame done', [c['text'] for c in observed['controls']])
        observed = self.call('fill', frame=child['frame'], label='Frame input', text='iframe value')
        self.assertEqual(next(c['value'] for c in observed['controls'] if c.get('name')=='child'), 'iframe value')

    def test_semantic_fill_select_checkbox_hover_and_accessible_state(self):
        observed = self.call('fill', label='Email address', text='verna@example.com')
        email = next(c for c in observed['controls'] if c.get('name')=='email')
        self.assertEqual(email['accessible_name'], 'Email address')
        self.assertEqual(email['value'], 'verna@example.com')
        observed = self.call('select', label='Country', option_label='Portugal')
        self.assertEqual(next(c['value'] for c in observed['controls'] if c.get('name')=='country'), 'pt')
        observed = self.call('check', label='I agree', checked=True)
        self.assertTrue(next(c['checked'] for c in observed['controls'] if c.get('name')=='agree'))
        observed = self.call('check', label='I agree', checked=False)
        self.assertFalse(next(c['checked'] for c in observed['controls'] if c.get('name')=='agree'))
        self.assertIn('Hovered', self.call('hover', test_id='hover')['text'])

    def test_read_find_headings_and_control_pagination(self):
        self.assertTrue(self.initial['text_truncated'])
        tail = self.call('read', offset=15000, limit=3000)
        self.assertIn('Needle near the end', tail['text'])
        found = self.call('find', query='needle NEAR the end')
        self.assertEqual(len(found['matches']), 1)
        self.assertGreater(found['matches'][0]['offset'], 12000)
        self.assertFalse(found['search_truncated'])
        page1 = self.call('inspect', controls_limit=2)
        page2 = self.call('inspect', controls_limit=2, controls_offset=page1['next_controls_offset'])
        self.assertEqual(len(page2['controls']), 2)
        self.assertNotEqual([c.get('name') for c in page1['controls']], [c.get('name') for c in page2['controls']])
        self.assertTrue(any(h['text']=='Shadow heading' for h in page2['headings']))

    def test_tabs_popups_history_and_last_tab_cleanup(self):
        new = self.call('new_tab', url='https://fixture.example/child')
        self.assertEqual(new['tab'], 1)
        self.assertEqual(len(new['tabs']), 2)
        selected = self.call('select_tab', tab=0)
        self.assertEqual(selected['tab'], 0)
        self.call('navigate', url='https://fixture.example/child')
        self.assertTrue(self.call('back')['url'].endswith('/main'))
        self.assertTrue(self.call('forward')['url'].endswith('/child'))
        self.assertTrue(self.call('reload')['url'].endswith('/child'))
        self.call('close_tab', tab=1)
        closed = self.call('close_tab', tab=0)
        self.assertEqual(closed['closed'], self.session)
        self.assertNotIn(self.session, self.worker.sessions)

    def test_popup_is_observable_without_silently_changing_active_tab(self):
        opened = self.call('click', selector='#popup')
        self.assertEqual(len(opened['tabs']), 2)
        self.assertEqual(opened['tab'], 0)
        self.assertIn('Inside frame', self.call('select_tab', tab=1)['text'])

    def test_dialogs_default_to_dismiss_and_acceptance_is_one_call_only(self):
        dismissed = self.call('click', selector='#confirm')
        self.assertIn('Dismissed', dismissed['text'])
        self.assertEqual(dismissed['dialogs'][-1]['decision'], 'dismissed')
        accepted = self.call('click', selector='#confirm', dialog_accept=True)
        self.assertIn('Accepted', accepted['text'])
        self.assertEqual(accepted['dialogs'][-1]['decision'], 'accepted')
        self.assertIn('Dismissed', self.call('click', selector='#confirm')['text'])
        prompt = self.call('click', selector='#prompt', dialog_accept=True, dialog_text='Verna')
        self.assertIn('Verna', prompt['text'])

    def test_scroll_page_and_container_and_screenshot_decodes(self):
        before = self.initial['viewport']['scroll_y']
        after = self.call('scroll', amount=400)
        self.assertGreater(after['viewport']['scroll_y'], before)
        self.call('scroll', selector='#scroller', amount=200)
        measured = self.call('evaluate', script="document.querySelector('#scroller').scrollTop")
        self.assertEqual(json.loads(measured['evaluation'])['value'], 200)
        from PIL import Image
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'control.png'
            shot = self.call('screenshot', selector='#confirm', path=str(path))
            self.assertEqual(shot['path'], str(path))
            with Image.open(path) as image:
                image.verify()
            with self.assertRaisesRegex(ValueError, 'already exists'):
                self.call('screenshot', path=str(path))

    def test_selector_wait_cancels_and_missing_target_has_bounded_timeout(self):
        event = threading.Event()
        timer = threading.Timer(.1, event.set)
        timer.start()
        started = time.monotonic()
        try:
            with execution.scope(execution.ExecutionControl(event)):
                with self.assertRaises(execution.OperationStopped):
                    self.call('wait', selector='#never', timeout_ms=30000)
        finally:
            timer.join()
        self.assertLess(time.monotonic()-started, 2)
        started = time.monotonic()
        failed = self.call('wait', selector='#never', timeout_ms=100)
        self.assertEqual(failed['status'], 'error')
        self.assertLess(time.monotonic()-started, 2)

    def test_invalid_observation_arguments_do_not_perform_mutation(self):
        with self.assertRaises(ValueError):
            self.call('click', selector='#remove', controls_limit=0)
        self.assertTrue(any(c['id']=='remove' for c in self.call('inspect')['controls']))

    def test_infinite_javascript_is_interrupted_and_session_recovers(self):
        from playwright.sync_api import Error
        started = time.monotonic()
        with self.assertRaises((ValueError, Error)):
            self.call('evaluate', script='while(true){}', timeout_ms=200)
        self.assertLess(time.monotonic()-started, 2)
        self.assertEqual(self.call('inspect')['title'], 'Browser laboratory')

    def test_control_pagination_across_frame_boundary_and_read_offsets(self):
        observed = self.call('wait', seconds=.1)
        child = next(f for f in observed['frames'] if f['frame']>0)
        main_total = observed['frames'][0]['controls_total']
        tail = self.call('inspect', controls_offset=main_total, controls_limit=2)
        self.assertEqual(len(tail['controls']), 2)
        self.assertTrue(all(c['frame']==child['frame'] for c in tail['controls']))
        child_text = self.call('read', offset=child['text_offset'], limit=100)
        self.assertTrue(child_text['text'].startswith('Inside frame'))
        self.assertFalse(self.call('find', query='literal .* not regex')['matches'])

    def test_wait_for_detached_ref_and_hidden_selector(self):
        ref = next(c['ref'] for c in self.initial['controls'] if c['id']=='remove')
        self.call('evaluate', script="document.querySelector('#remove').remove()")
        observed = self.call('wait', ref=ref, state='detached', timeout_ms=300)
        self.assertNotEqual(observed.get('status'), 'error')
        self.call('evaluate', script="document.querySelector('#confirm').hidden=true")
        observed = self.call('wait', selector='#confirm', state='hidden', timeout_ms=300)
        self.assertNotEqual(observed.get('status'), 'error')

    def test_failed_post_action_snapshot_never_repeats_the_click(self):
        from playwright.sync_api import Error
        self.call('evaluate', script="document.querySelector('#confirm').onclick=()=>{document.body.dataset.clicks=String(Number(document.body.dataset.clicks||0)+1)}")
        with patch('tools.browser_actions.BrowserActions._snapshot', side_effect=Error('Document changed')):
            incomplete = self.call('click', selector='#confirm')
        self.assertEqual(incomplete['status'], 'incomplete')
        self.assertTrue(incomplete['action_performed'])
        measured = self.call('evaluate', script='document.body.dataset.clicks')
        self.assertEqual(json.loads(measured['evaluation'])['value'], '1')

    def test_submit_click_requires_external_verification_and_waits_for_render(self):
        self.call('evaluate',script="""(()=>{const b=document.createElement('button');b.type='submit';b.id='submit-fixture';b.textContent='Save';b.onclick=()=>setTimeout(()=>document.querySelector('#result').textContent='Server responded',200);document.body.append(b)})()""")
        outcome=self.call('click',selector='#submit-fixture')
        self.assertEqual(outcome['status'],'incomplete')
        self.assertTrue(outcome['action_performed'])
        self.assertEqual(outcome['submission']['state'],'unverified')
        self.assertIn('Server responded',outcome['text'])


class BrowserContractTests(unittest.TestCase):
    def test_browser_actions_follow_registered_confirmation_policy(self):
        for action in ('click','type','fill','press','hover','select','check','evaluate',
                       'inspect','read','find','scroll','tabs'):
            self.assertFalse(registry.requer_confirmacao('browser', {'action':action}), action)
            self.assertFalse(registry.requer_confirmacao('browser', {'action':action,'dialog_accept':True}), action)

    def test_schema_and_normalized_errors(self):
        from jsonschema import Draft202012Validator
        Draft202012Validator.check_schema(browser.SCHEMA['function']['parameters'])
        data = tool_result.normalize({'status':'error','error':'stale ref','action_performed':False})
        self.assertFalse(data['ok'])
        self.assertEqual(data['status'], 'error')

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
