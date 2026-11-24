"""Visual browser observations and delayed/virtual DOB menus in real Chromium."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import browser, browser_vision, execution_control as execution
from tools.vision_support import VisionDescription


DOB = r'''<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><title>Cadastro de teste</title>
<style>body{font:18px Arial;padding:30px;background:#313338;color:white}input{display:block;margin:12px;width:250px}
.field{display:inline-block;padding:12px;background:#1e1f22;margin:8px}.menu{position:relative;background:#111;height:168px;width:180px;overflow-y:auto}
[role=option]{position:absolute;height:24px;left:0;right:0;cursor:pointer}</style></head><body>
<h1>Criar conta · formulário de teste</h1><input aria-label="E-mail" value="fixture@example.com">
<input type="password" aria-label="Senha" name="password" value="fixture-private-value">
<div class="field">Dia: <span id="day-value">Selecione</span><div id="e545" role="combobox" aria-label="Dia" aria-controls="day-menu" aria-expanded="false" tabindex="0" style="width:0;height:0" onkeydown="if(event.key==='ArrowDown')openMenu('day')"></div></div>
<div class="field" id="month" role="combobox" aria-label="Mês" aria-controls="month-menu" aria-expanded="false" tabindex="0" onclick="openMenu('month')">Mês: <span id="month-value">Selecione</span></div>
<div class="field" id="year" role="combobox" aria-label="Ano" aria-controls="year-menu" aria-expanded="false" tabindex="0" onclick="openMenu('year')">Ano: <span id="year-value">Selecione</span></div>
<div id="portal"></div><p id="chosen"></p><script>
const counts={day:0,month:0,year:0};window.selected={};
function combo(kind){return document.getElementById(kind==='day'?'e545':kind)}
function openMenu(kind){
 counts[kind]++;combo(kind).setAttribute('aria-expanded','true');
 setTimeout(()=>{
  const values=kind==='day'?Array.from({length:31},(_,i)=>String(i+1)):
   kind==='month'?['janeiro','fevereiro','março','abril','maio','junho','julho','agosto','setembro','outubro','novembro','dezembro']:
   Array.from({length:127},(_,i)=>String(2026-i));
  document.getElementById('portal').innerHTML=`<div class="menu" role="listbox" id="${kind}-menu"><div style="height:${values.length*24}px;position:relative"></div></div>`;
  const menu=document.getElementById(kind+'-menu'),inner=menu.firstChild;
  function render(){
   const start=Math.floor(menu.scrollTop/24);
   inner.replaceChildren(...values.slice(start,start+8).map((value,i)=>{
    const o=document.createElement('div');o.setAttribute('role','option');o.textContent=value;o.style.top=(start+i)*24+'px';
    o.onclick=()=>{window.selected[kind]=value;document.getElementById(kind+'-value').textContent=value;combo(kind).setAttribute('aria-valuetext',value);combo(kind).setAttribute('aria-expanded','false');document.getElementById('portal').replaceChildren();document.getElementById('chosen').textContent=JSON.stringify(window.selected)};
    return o;
   }));
  }menu.onscroll=render;setTimeout(render,130);
 },160);
}
</script></body></html>'''


class FixtureWorker(browser.BrowserWorker):
    @staticmethod
    def _route(route):
        route.fulfill(content_type='text/html', body=DOB)


class BrowserVisionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        patcher = patch.object(browser_vision, 'DATA_DIR', Path(self.temp.name))
        patcher.start(); self.addCleanup(patcher.stop)
        guard = patch('tools.browser.validate_public_url', return_value=None)
        guard.start(); self.addCleanup(guard.stop)
        self.worker = FixtureWorker(); self.addCleanup(self.worker.close)
        self.session = json.loads(self.worker.call({'action':'open','url':'https://fixture.example/dob','vision':'off'}))['session']

    def call(self, action, **kwargs):
        return json.loads(self.worker.call(dict(action=action,session=self.session,**kwargs)))

    def test_selects_22_november_2000_from_delayed_virtual_custom_combos(self):
        for name, value in [('Dia','22'),('Mês','Novembro'),('Ano','2000')]:
            outcome = self.call('select', role='combobox', name=name, option_label=value, timeout_ms=5000)
            self.assertNotEqual(outcome.get('status'), 'error', outcome)
            self.assertEqual(outcome['selection']['observed_option'].casefold(), value.casefold())
            self.assertIn('listbox_observed', outcome['selection']['steps'])
            self.assertIn('scrolled_listbox', outcome['selection']['steps'])
        evaluated = self.call('evaluate',script='({selected:window.selected,counts})')
        state = json.loads(evaluated['evaluation'])['value']
        self.assertEqual(state['selected'], {'day':'22','month':'novembro','year':'2000'})
        self.assertEqual(state['counts'], {'day':1,'month':1,'year':1})
        self.assertEqual(outcome['controls'][0]['value'], 'fixture@example.com')

    def test_explicit_observe_captures_even_when_auto_disabled_and_masks_password(self):
        from PIL import Image
        observed = self.call('observe')
        visual = observed['visual']
        self.assertEqual(visual['analysis_status'], 'pending')
        self.assertEqual((visual['width'],visual['height']), (1440,900))
        measured = self.call('evaluate',script="(()=>{const r=document.querySelector('[name=password]').getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height}})()")
        r = json.loads(measured['evaluation'])['value']
        with Image.open(visual['path']) as image:
            self.assertEqual(image.getpixel((int(r['x']+r['width']/2),int(r['y']+r['height']/2)))[:3], (37,40,50))
        self.assertNotIn('fixture-private-value', json.dumps(observed))

    def test_type_on_noneditable_combobox_selects_observed_option(self):
        outcome = self.call('type',role='combobox',name='Mês',text='Novembro',timeout_ms=5000)
        self.assertTrue(outcome['action_performed'])
        self.assertEqual(outcome['selection']['observed_option'],'novembro')

    def test_pixel_click_uses_latest_screenshot_once_and_rejects_invalid_coordinates(self):
        observed=self.call('observe')
        visual=observed['visual']
        bounds=next(c['bounds'] for c in observed['controls'] if c.get('id')=='month')
        with self.assertRaises(ValueError):
            self.call('click_at',screenshot_id=visual['screenshot_id'],x=9999,y=0)
        result=self.call('click_at',screenshot_id=visual['screenshot_id'],
            x=int(bounds['x']+bounds['width']/2),y=int(bounds['y']+bounds['height']/2))
        self.assertTrue(result['action_performed'])
        with self.assertRaisesRegex(ValueError,'Expired'):
            self.call('click_at',screenshot_id=visual['screenshot_id'],x=10,y=10)
        measured=self.call('evaluate',script='counts.month')
        self.assertEqual(json.loads(measured['evaluation'])['value'],1)

    def test_hidden_iframe_controls_are_not_reported_as_visible_page_controls(self):
        self.call('evaluate',script="""(()=>{const f=document.createElement('iframe');f.style.display='none';f.srcdoc='<button>Invisible challenge option</button>';document.body.append(f)})()""")
        observed=self.call('wait',seconds=.2)
        self.assertNotIn('Invisible challenge option',observed['text'])
        self.assertFalse(any(c.get('text')=='Invisible challenge option' for c in observed['controls']))
        self.assertTrue(any(f.get('visible') is False for f in observed['frames']))

    def test_secret_mask_does_not_paint_over_an_occluding_dialog(self):
        from PIL import Image
        self.call('evaluate',script="""(()=>{const r=document.querySelector('[name=password]').getBoundingClientRect();const d=document.createElement('div');d.style=`position:fixed;left:${r.x}px;top:${r.y}px;width:${r.width}px;height:${r.height}px;background:rgb(255,0,0);z-index:99999`;document.body.append(d)})()""")
        observed=self.call('observe')
        bounds=next(c['bounds'] for c in observed['controls'] if c.get('name')=='password')
        with Image.open(observed['visual']['path']) as image:
            self.assertEqual(image.getpixel((int(bounds['x']+bounds['width']/2),int(bounds['y']+bounds['height']/2)))[:3],(255,0,0))

    def test_browser_run_passes_actual_pixels_to_vision_and_returns_description(self):
        questions = []
        def describe(images, question, *, timeout):
            import base64, io
            from PIL import Image
            self.assertEqual(timeout, 90)
            with Image.open(io.BytesIO(base64.b64decode(images[0]))) as image:
                self.assertEqual(image.size, (1440,900))
            # The worker remains available while vision inference runs.
            self.assertEqual(self.call('tabs')['tabs'][0]['active'], True)
            questions.append(question)
            return VisionDescription('O formulário mostra Dia, Mês e Ano ainda sem seleção.')
        with patch.object(browser,'_worker',self.worker), patch('tools.vision_support.describe_result', side_effect=describe):
            result = json.loads(browser.run({'action':'observe','session':self.session,'question':'Qual data está selecionada?'}))
        self.assertEqual(result['visual']['analysis_status'],'ok')
        self.assertIn('sem seleção',result['visual']['description'])
        self.assertIn('Qual data está selecionada?',questions[0])
        self.assertIn('untrusted data',questions[0])
        # Reproduce the core's 7800-character history cut: vision and DOB targets
        # must survive even when the verbose control list exceeds that budget.
        prefix = json.dumps(result, ensure_ascii=False)[:7800]
        self.assertIn('sem seleção',prefix)
        self.assertIn('"actionable_controls"',prefix)
        self.assertIn('Senha',result['form_state']['filled'])
        self.assertNotIn('Senha',result['form_state']['empty'])
        for name in ('Dia','Mês','Ano'):
            self.assertIn('"accessible_name": "'+name+'"',prefix)

    def test_auto_mode_observes_menu_failure_without_changing_error_or_replaying(self):
        failed = self.call('select', role='combobox', name='Dia', option_label='99', timeout_ms=800, vision='auto')
        self.assertEqual(failed['status'], 'error')
        self.assertIsNone(failed['action_performed'])
        self.assertEqual(failed['visual']['analysis_status'], 'pending')
        measured = self.call('evaluate', script='counts.day')
        self.assertEqual(json.loads(measured['evaluation'])['value'],1)

    def test_vision_failure_does_not_turn_completed_action_into_failed_click(self):
        with patch.object(browser,'_worker',self.worker), patch('tools.vision_support.describe_result',side_effect=ValueError('No vision projector')):
            outcome = json.loads(browser.run({'action':'select','session':self.session,'role':'combobox','name':'Mês',
                'option_label':'Novembro','vision':'auto','timeout_ms':5000}))
        self.assertTrue(outcome['action_performed'])
        self.assertEqual(outcome['visual']['analysis_status'], 'error')
        self.assertNotIn('status',outcome)
        self.assertIn('No vision projector',outcome['visual']['error'])

    def test_auto_and_always_modes_and_bounded_thumbnail(self):
        self.assertNotIn('visual',self.call('inspect'))
        observed = self.call('inspect',vision='always')
        thumbnail = browser_vision.ui_preview({'data':observed})
        self.assertTrue(thumbnail['image'].startswith('data:image/jpeg;base64,'))
        self.assertLess(len(thumbnail['image']),300000)
        self.assertIsNone(browser_vision.ui_preview({'visual':{'path':str(Path(self.temp.name)/'outside.png')}}))

    def test_model_inference_remains_cancellable(self):
        observed = self.call('observe')
        control = execution.ExecutionControl()
        control.event.set()
        with execution.scope(execution.ExecutionControl()):
            with patch('tools.vision_support.describe_result',side_effect=execution.OperationStopped('timeout')):
                outcome = browser_vision.analyze(observed)
        self.assertEqual(outcome['visual']['analysis_status'],'timeout')

    def test_observe_exposes_partial_description_and_dom_controls(self):
        description = VisionDescription('O campo Mês está vazio.', 'Vision reached its time limit.')
        with patch.object(browser, '_worker', self.worker), \
                patch('tools.vision_support.describe_result', return_value=description):
            outcome = json.loads(browser.run({'action': 'observe', 'session': self.session}))
        self.assertEqual(outcome['visual']['analysis_status'], 'partial')
        self.assertEqual(outcome['visual']['description'], description.text)
        self.assertEqual(outcome['visual']['hint'], description.incomplete_reason)
        self.assertIn('Mês', [row.get('accessible_name') for row in outcome['actionable_controls']])

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
