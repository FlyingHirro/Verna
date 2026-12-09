"""Companion UI exercised in Chromium with a simulated native transport."""
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = r'''
window.fixture = {
  paired:sessionStorage.getItem('paired') === 'true',calls:[],polls:[],failSend:false,
  state:{protocol:1,instance:'test-instance',cursor:0,conversations:[{id:1,titulo:'Primeira conversa',preview:''},{id:2,titulo:'Outra ideia',preview:'No computador'}],requests:[],tasks:[],pending:{},live:{}},
  history:{1:[],2:[{id:1,role:'user',content:'Uma ideia no PC'}]}
};
if(sessionStorage.getItem('rich'))fixture.state.capabilities={chat:2};
const persistedRecord = () => JSON.parse(sessionStorage.getItem('richRecord') || 'null');
const copy = data => JSON.parse(JSON.stringify(data));
const reply = (id,data,error=null) => setTimeout(()=>window.nativeResult(id,copy(data),error),0);
window.VernaNative = {
  config(id){reply(id,{endpoint:'http://192.168.1.10:8765',paired:fixture.paired});},
  pair(id,address,key){fixture.paired=true;sessionStorage.setItem('paired','true');fixture.calls.push({path:'pair',address,key});reply(id,fixture.state);},
  forget(id){fixture.paired=false;reply(id,{});}, background(){},
  loadState(id){reply(id,JSON.parse(sessionStorage.getItem('draftState') || '{}'));},
  saveState(id,body){sessionStorage.setItem('draftState',body);reply(id,{});},
  copy(id,text){fixture.calls.push({path:'copy',text});reply(id,{});},
  speak(id,text,token){fixture.calls.push({path:'speak',text,token});reply(id,{});},
  microphone(id,start,cid){fixture.calls.push({path:'microphone',start,cid});reply(id,start ? {} : {text:'Ditado concluído'});},
  request(id,method,path,body){
    const data=JSON.parse(body);fixture.calls.push({method,path,data});
    if(path.startsWith('/v1/events')){fixture.polls.push(id);return;}
    if(path==='/v1/state')return reply(id,fixture.state);
    if(path==='/v2/catalog')return reply(id,{items:[],thinking:[{value:'desligado',label:'Desligado'}]});
    if(path==='/v2/workspace'||path==='/v2/tasks')return reply(id,{items:[]});
    if(path==='/v2/conversations')return reply(id,{items:fixture.state.conversations});
    if(path==='/v2/history')return reply(id,{items:fixture.history[data.conversation_id]||[],offset:0,total:0,has_more:false});
    if(path==='/v2/request')return reply(id,{record:persistedRecord()});
    if(path==='/v2/messages'){
      sessionStorage.setItem('richRecord',JSON.stringify({request_id:data.request_id,conversation_id:data.conversation_id,status:'finished'}));
      return reply(id,null,'A resposta se perdeu depois do envio');
    }
    if(path.startsWith('/v1/history')){const cid=new URL('http://test'+path).searchParams.get('conversation_id');return reply(id,{items:fixture.history[cid]||[],offset:0,total:(fixture.history[cid]||[]).length,has_more:false});}
    if(path==='/v1/messages'){
      if(fixture.failSend)return reply(id,null,'Falha simulada de rede');
      const record={request_id:data.request_id,conversation_id:data.conversation_id,status:'running'};
      fixture.state.requests=[record];fixture.history[data.conversation_id].push({id:20,role:'user',content:data.text});reply(id,record);return;
    }
    if(path==='/v1/conversations'){const cid=fixture.state.conversations.length+1;fixture.state.conversations.unshift({id:cid,titulo:'Nova conversa',preview:''});fixture.history[cid]=[];return reply(id,{id:cid});}
    if(path==='/v1/confirm'){delete fixture.state.pending.confirm;return reply(id,{ok:true});}
    if(path==='/v1/menu'){delete fixture.state.pending.menu;return reply(id,{ok:true});}
    if(path==='/v1/computer')return reply(id,{services:{},models:{models:[{name:'Modelo do PC',path:'C:/models/fixture.gguf',selected:true}]}});
    reply(id,{ok:true});
  }
};
window.fixtureEmit = (kind,data) => {
  const seq=++fixture.state.cursor;
  if(kind==='confirm'||kind==='menu')fixture.state.pending[kind]=data;
  if(kind.endsWith('_closed'))delete fixture.state.pending[kind.split('_')[0]];
  if(kind==='text'){
    const live=fixture.state.live[String(data.conversation_id)] ||= {text:'',thought:''};
    if(data.kind==='reset')live.text='';
    if(data.kind==='keep'){if(live.text.trim())live.kept=(live.kept||'')+live.text+'\n\n';live.text='';}
    if(data.kind==='delta')live.text+=data.text;
  }
  if(kind==='finished'){
    fixture.state.requests=fixture.state.requests.map(r=>({...r,status:'finished'}));
    fixture.history[data.conversation_id].push({id:21,role:'assistant',content:data.result});
    delete fixture.state.live[String(data.conversation_id)];
  }
  const id=fixture.polls.shift();
  if(!id)throw new Error('No pending poll');
  reply(id,{instance:'test-instance',cursor:seq,events:[{seq,kind,data}],reset:false});
};
'''


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


class MobileFrontendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Quiet, directory=str(ROOT / 'android/app/src/main/assets')))
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        # Playwright's wait_for_function uses eval internally; the app itself never does.
        self.context = self.browser.new_context(viewport={'width': 412, 'height': 915}, is_mobile=True, has_touch=True, bypass_csp=True)
        self.addCleanup(self.context.close)
        self.page = self.context.new_page()
        self.errors = []
        self.page.on('pageerror', lambda error: self.errors.append(str(error)))
        self.page.add_init_script(BRIDGE)
        self.page.goto(f'http://127.0.0.1:{self.server.server_port}/')
        self.page.wait_for_function('document.querySelector("#address").value.length>0')

    def pair(self):
        self.page.locator('#secret').fill('a' * 43)
        self.page.locator('#connectButton').click()
        self.page.wait_for_function('fixture.polls.length>0')

    def emit(self, kind, data):
        self.page.wait_for_function('fixture.polls.length>0')
        self.page.evaluate('([kind,data]) => fixtureEmit(kind,data)', [kind, data])
        self.page.wait_for_function('fixture.polls.length>0')

    def send(self, text='Olá, Verna'):
        self.page.locator('#prompt').fill(text)
        self.page.locator('#sendButton').click()
        self.page.wait_for_function('fixture.state.requests.length>0')

    def test_pairing_clears_secret_and_shows_connected_welcome(self):
        self.pair()
        self.assertTrue(self.page.locator('#welcome').is_visible())
        self.assertEqual(self.page.locator('#secret').input_value(), '')
        self.assertEqual(self.page.locator('#connectionText').inner_text(), 'Conectada ao computador')
        self.assertEqual(self.errors, [])

    def test_pairing_accepts_the_bare_tailscale_ipv4_address(self):
        self.page.locator('#address').fill('100.80.12.34')
        self.pair()
        pair = self.page.evaluate("fixture.calls.find(call => call.path === 'pair')")
        self.assertEqual(pair['address'], 'http://100.80.12.34:8765')
        self.assertEqual(self.errors, [])

    def test_pairing_accepts_an_address_capitalized_by_android_keyboard(self):
        self.page.locator('#address').fill('Http://100.80.12.34:8765')
        self.pair()
        pair = self.page.evaluate("fixture.calls.find(call => call.path === 'pair')")
        self.assertEqual(pair['address'], 'http://100.80.12.34:8765')

    def test_switching_to_tailscale_keeps_the_current_draft(self):
        self.pair()
        self.page.locator('#prompt').fill('Rascunho antes de sair de casa')
        self.page.locator('#brand').click()
        self.page.locator('#changeAddress').click()
        self.page.locator('#address').fill('100.80.12.34')
        self.page.locator('#secret').fill('a' * 43)
        self.page.locator('#connectButton').click()
        self.page.wait_for_function("fixture.calls.filter(call => call.path === 'pair').length === 2")
        self.page.locator('#brand').click()
        self.assertEqual(self.page.locator('#savedAddress').inner_text(), 'http://100.80.12.34:8765')
        self.page.locator('#closeConnection').click()
        self.assertEqual(self.page.locator('#prompt').input_value(), 'Rascunho antes de sair de casa')
        self.assertFalse(self.page.evaluate("fixture.calls.some(call => call.path === 'forget')"))
        self.assertEqual(self.errors, [])

    def test_rich_submission_is_reconciled_after_webview_restart(self):
        self.page.evaluate("sessionStorage.setItem('rich','1');fixture.state.capabilities={chat:2}")
        self.pair()
        self.assertTrue(self.page.locator('#thinking').is_hidden())
        self.page.locator('#toolsButton').click()
        self.page.locator('#thinking').select_option('desligado')
        self.page.locator('#deepButton').click()
        self.page.locator('#modeButton').click()
        self.page.evaluate("window.mobileBack()")
        self.assertTrue(self.page.locator('#toolsSheet').is_hidden())
        self.assertEqual(self.page.locator('#activeOptions').inner_text(), 'Autônomo · Pesquisa profunda · Pensamento: Desligado')
        self.page.locator('#prompt').fill('Investigue este caso.')
        self.page.locator('#sendButton').click()
        self.page.wait_for_function("sessionStorage.getItem('richRecord') !== null")
        sent = self.page.evaluate("fixture.calls.find(c => c.path === '/v2/messages').data")
        saved = self.page.evaluate("JSON.parse(sessionStorage.getItem('draftState')).pending['1']")
        self.assertEqual(sent, saved)
        self.assertTrue(sent['deep'])
        self.assertTrue(sent['autonomous'])
        self.assertEqual(sent['thinking'], 'desligado')
        self.page.reload()
        self.page.wait_for_function("fixture.calls.some(c => c.path === '/v2/request')")
        self.page.wait_for_function("document.querySelector('#prompt').value === ''")
        self.assertFalse(self.page.evaluate("fixture.calls.some(c => c.path === '/v2/messages')"))
        self.assertEqual(self.errors, [])

    def test_stream_reset_finish_and_model_html_is_only_text(self):
        self.pair()
        self.send()
        self.emit('text', {'conversation_id': 1, 'kind': 'delta', 'text': 'Parcial rejeitada'})
        self.assertIn('Parcial rejeitada', self.page.locator('#streamText').inner_text())
        self.emit('text', {'conversation_id': 1, 'kind': 'reset'})
        self.emit('text', {'conversation_id': 1, 'kind': 'delta', 'text': '<img src=x onerror=alert(1)>Resposta final'})
        self.assertEqual(self.page.locator('#streamText img').count(), 0)
        self.emit('finished', {'conversation_id': 1, 'request_id': 'x', 'result': 'Resposta final'})
        self.assertIn('Resposta final', self.page.locator('#messageList').inner_text())
        self.assertNotIn('Parcial rejeitada', self.page.locator('#messageList').inner_text())
        self.assertTrue(self.page.locator('#stopButton').is_hidden())
        self.assertEqual(self.errors, [])

    def test_text_kept_before_tool_calls_survives_the_next_reset(self):
        self.pair()
        self.send()
        self.emit('text', {'conversation_id': 1, 'kind': 'delta', 'text': 'Resposta completa'})
        self.emit('text', {'conversation_id': 1, 'kind': 'keep'})
        self.emit('text', {'conversation_id': 1, 'kind': 'reset'})
        self.emit('text', {'conversation_id': 1, 'kind': 'delta', 'text': 'Rascunho'})
        self.emit('text', {'conversation_id': 1, 'kind': 'reset'})
        self.emit('text', {'conversation_id': 1, 'kind': 'delta', 'text': 'Continuação'})
        # Streamed text is redrawn at most every 90 ms, so wait for the last draw.
        self.page.wait_for_function("document.querySelector('#streamText').textContent.includes('Continuação')")
        shown = self.page.locator('#streamText').inner_text()
        self.assertIn('Resposta completa', shown)
        self.assertIn('Continuação', shown)
        self.assertNotIn('Rascunho', shown)
        self.assertEqual(self.errors, [])

    def test_approval_can_be_denied_or_resolved_on_pc(self):
        self.pair()
        self.emit('confirm', {'id': 2, 'nome': 'run_command', 'args': {'command': 'example'}, 'conversation_id': 1})
        self.assertTrue(self.page.locator('#approvalSheet').is_visible())
        self.page.locator('#approvalNo').click()
        self.page.wait_for_function('!document.querySelector("#approvalSheet").open')
        self.assertFalse(self.page.evaluate('fixture.calls.find(c=>c.path==="/v1/confirm").data.accepted'))
        self.emit('confirm', {'id': 3, 'nome': 'example', 'args': {}})
        self.emit('confirm_closed', 3)
        self.assertFalse(self.page.locator('#approvalSheet').is_visible())

    def test_interaction_menu_sends_custom_answer(self):
        self.pair()
        self.emit('menu', {'id': 'menu1', 'question': 'Qual nome?', 'options': ['Alpha', 'Beta'], 'allow_custom': True})
        self.page.locator('#customAnswer').fill('Meu projeto')
        self.page.locator('#customAnswerForm button').click()
        self.page.wait_for_function('!document.querySelector("#approvalSheet").open')
        self.assertEqual(self.page.evaluate('fixture.calls.find(c=>c.path==="/v1/menu").data.value'), 'Meu projeto')

    def test_network_error_preserves_draft_and_retry_request_id(self):
        self.pair()
        self.page.evaluate('fixture.failSend=true')
        self.page.locator('#prompt').fill('Pedido importante')
        self.page.locator('#sendButton').click()
        self.page.wait_for_function('document.querySelector("#notice").textContent.includes("Falha simulada")')
        self.assertEqual(self.page.locator('#prompt').input_value(), 'Pedido importante')
        self.page.evaluate('fixture.failSend=false')
        self.page.locator('#sendButton').click()
        self.page.wait_for_function('fixture.state.requests.length>0')
        ids = self.page.evaluate('fixture.calls.filter(c=>c.path==="/v1/messages").map(c=>c.data.request_id)')
        self.assertEqual(len(ids), 2)
        self.assertEqual(ids[0], ids[1])

    def test_changing_conversation_keeps_drafts_and_does_not_mix_streams(self):
        self.pair()
        self.page.locator('#prompt').fill('Rascunho privado')
        self.page.locator('#historyButton').click()
        self.page.locator('.conversation-item').nth(1).click()
        self.page.wait_for_function('document.querySelector("#messageList").textContent.includes("Uma ideia no PC")')
        self.emit('text', {'conversation_id': 1, 'kind': 'delta', 'text': 'De outra conversa'})
        self.assertNotIn('De outra conversa', self.page.locator('#streamText').inner_text())
        self.page.locator('#historyButton').click()
        self.page.locator('.conversation-item').first.click()
        self.assertEqual(self.page.locator('#prompt').input_value(), 'Rascunho privado')

    def test_model_is_loaded_on_pc_and_task_opens_conversation(self):
        self.pair()
        self.page.evaluate('fixture.state.tasks=[{id:"t",conversation_id:2,objective:"Tarefa no computador",status:"completed"}]')
        self.page.locator('#computerTab').click()
        self.page.wait_for_selector('.model-apply')
        self.page.locator('.model-apply').click()
        self.page.wait_for_function('fixture.calls.some(c=>c.path==="/v1/model")')
        self.assertEqual(self.page.evaluate('fixture.calls.find(c=>c.path==="/v1/model").data.path'), 'C:/models/fixture.gguf')
        self.page.locator('.task').click()
        self.page.wait_for_function('document.querySelector("#messageList").textContent.includes("Uma ideia no PC")')

    def test_cancel_does_not_start_another_generation(self):
        self.pair()
        self.send()
        self.page.locator('#stopButton').click()
        self.page.wait_for_function('fixture.calls.some(c=>c.path==="/v1/cancel")')
        self.assertEqual(self.page.evaluate('fixture.calls.filter(c=>c.path==="/v1/messages").length'), 1)
        self.assertEqual(self.page.evaluate('fixture.calls.find(c=>c.path==="/v1/cancel").data.conversation_id'), 1)

    def test_small_screens_have_no_horizontal_overflow(self):
        for width, height in ((320, 568), (360, 640), (412, 915), (768, 1024)):
            self.page.set_viewport_size({'width': width, 'height': height})
            self.assertTrue(self.page.evaluate('document.body.scrollWidth<=innerWidth'), str(width))
        self.page.evaluate("fixture.state.capabilities={chat:2}")
        self.pair()
        for width, height in ((320, 568), (412, 915)):
            self.page.set_viewport_size({'width': width, 'height': height})
            self.assertTrue(self.page.evaluate('document.body.scrollWidth<=innerWidth'), str(width))
            bounds = self.page.locator('#sendButton').bounding_box()
            self.assertGreaterEqual(bounds['y'], 0)
            self.assertLessEqual(bounds['y'] + bounds['height'], height)
            self.assertLessEqual(self.page.locator('#messageForm').bounding_box()['height'], 56)
            self.page.locator('#toolsButton').click()
            self.assertTrue(self.page.locator('#thinking').is_visible())
            self.page.evaluate('window.mobileBack()')
        self.page.locator('#prompt').focus()
        self.page.evaluate('window.mobileKeyboard(true)')
        self.assertTrue(self.page.locator('#bottomNav').is_hidden())
        self.page.evaluate('window.mobileKeyboard(false)')
        self.assertTrue(self.page.locator('#bottomNav').is_visible())

    def test_recording_stops_in_the_conversation_where_it_started(self):
        self.page.evaluate("fixture.state.capabilities={chat:2}")
        self.pair()
        self.page.get_by_role('button', name='Ditar', exact=True).click()
        self.page.wait_for_selector('#recordingStatus')
        self.page.locator('#historyButton').click()
        self.page.locator('.conversation-item').nth(1).click()
        self.page.wait_for_function('document.querySelector("#messageList").textContent.includes("Uma ideia no PC")')
        self.page.get_by_role('button', name='Parar gravação').click()
        self.page.wait_for_function('document.querySelector("#recordingStatus").hidden')
        self.assertEqual(self.page.locator('#prompt').input_value(), '')
        self.assertEqual(self.page.evaluate("fixture.calls.filter(c => c.path === 'microphone').map(c => c.cid)"), [1, 1])
        self.page.locator('#historyButton').click()
        self.page.locator('.conversation-item').first.click()
        self.assertEqual(self.page.locator('#prompt').input_value(), 'Ditado concluído')

    def test_message_actions_and_single_playback_toggle(self):
        self.page.evaluate("""fixture.state.capabilities={chat:2};
            fixture.history[1]=[{id:10,role:'assistant',content:'Uma resposta.'}];""")
        self.pair()
        self.page.get_by_role('button', name='Ouvir', exact=True).click()
        self.page.get_by_role('button', name='Parar voz', exact=True).click()
        self.page.get_by_role('button', name='Ouvir', exact=True).click()
        self.page.wait_for_function("fixture.calls.filter(c => c.path === 'speak').length === 3")
        self.page.evaluate("""const calls=fixture.calls.filter(c=>c.path==='speak');
            window.mobileSpeechEnded(calls[0].token, null);""")
        self.assertTrue(self.page.get_by_role('button', name='Parar voz', exact=True).is_visible())
        self.page.evaluate("window.mobileSpeechEnded(fixture.calls.filter(c=>c.path==='speak').at(-1).token, null)")
        self.assertTrue(self.page.get_by_role('button', name='Ouvir', exact=True).is_visible())
        self.page.get_by_role('button', name='Mais ações da mensagem').click()
        self.assertTrue(self.page.get_by_role('button', name='Ramificar').is_visible())
        self.page.get_by_role('button', name='Copiar Markdown').click()
        self.page.wait_for_function("fixture.calls.some(c=>c.path==='copy' && c.text==='Uma resposta.')")

    def test_finishing_a_response_keeps_the_reading_position(self):
        self.page.evaluate("""fixture.history[1]=Array.from({length:25}, (_, i) =>
            ({id:i+100,role:'assistant',content:'Resposta anterior '.repeat(15)}));""")
        self.pair()
        self.send()
        self.page.wait_for_function("""() => {
            const messages = document.querySelector('#messages');
            return !document.querySelector('#stopButton').hidden &&
                messages.scrollHeight - messages.scrollTop - messages.clientHeight < 2;
        }""")
        self.page.locator('#messages').evaluate('el => el.scrollTop=180')
        self.page.wait_for_selector('#latestButton')
        self.emit('text', {'conversation_id': 1, 'kind': 'delta', 'text': 'Última resposta'})
        self.emit('finished', {'conversation_id': 1, 'request_id': 'x', 'result': 'Última resposta'})
        self.assertEqual(self.page.locator('#messages').evaluate('el => el.scrollTop'), 180)
        self.page.locator('#latestButton').click()
        self.page.wait_for_function('document.querySelector("#latestButton").hidden')

    def test_workspace_secondary_navigation_and_android_back(self):
        self.page.evaluate("fixture.state.capabilities={chat:2}")
        self.pair()
        self.page.locator('#workspaceTab').click()
        self.page.locator('#moreWorkspace').click()
        self.page.locator('#workspaceSheet').get_by_role('button', name='Lembretes').click()
        self.assertEqual(self.page.locator('#moreWorkspace').inner_text(), 'Lembretes ⌄')
        self.page.get_by_role('button', name='Novo lembrete').wait_for()
        self.page.locator('#moreWorkspace').click()
        self.page.evaluate('window.mobileBack()')
        self.assertTrue(self.page.locator('#workspaceSheet').is_hidden())
        self.page.evaluate('window.mobileBack()')
        self.assertEqual(self.page.locator('#chatTab').get_attribute('aria-current'), 'page')

    def test_offline_phone_waits_for_the_network_instead_of_retrying(self):
        self.pair()
        self.context.set_offline(True)
        polls = "fixture.calls.filter(c => c.path.startsWith('/v1/events')).length"
        before = self.page.evaluate(polls)
        self.page.evaluate("window.nativeResult(fixture.polls.shift(), null, 'Sem rede')")
        self.page.wait_for_function("document.querySelector('#connectionText').textContent === 'Sem rede no celular'")
        self.page.wait_for_timeout(1700)  # Longer than the first online retry delay.
        self.assertEqual(self.page.evaluate(polls), before)
        self.context.set_offline(False)
        self.page.wait_for_function(f"{polls} > {before}")
        self.assertEqual(self.errors, [])

    def test_battery_saver_stops_animations(self):
        self.pair()
        self.page.evaluate('window.mobilePowerSave(true)')
        self.assertTrue(self.page.evaluate("document.documentElement.classList.contains('power-save')"))
        self.page.evaluate('window.mobilePowerSave(false)')
        self.assertFalse(self.page.evaluate("document.documentElement.classList.contains('power-save')"))

    def test_forget_credentials_returns_to_pairing_and_clears_messages(self):
        self.pair()
        self.page.locator('#brand').click()
        self.page.locator('#forgetButton').click()
        self.page.wait_for_selector('#pairView', state='visible')
        self.assertEqual(self.page.locator('#messageList').inner_text(), '')
        self.assertFalse(self.page.evaluate('fixture.paired'))
        self.assertEqual(self.errors, [])

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
