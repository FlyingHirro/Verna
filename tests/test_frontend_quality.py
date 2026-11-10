"""Run the shipped frontend in Chromium against an isolated mock desktop bridge."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import base64
import threading
import unittest
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]

BRIDGE = r'''
window.__calls = [];
window.__attachmentMeta = {};
window.__messages = Array.from({length:250},(_,i)=>({id:i+1,role:i%2?'assistant':'user',content:`Historical message ${i}`}));
const chats = [{id:1,titulo:'Quality fixture',preview:'Example',atualizado_em:1,project_id:null}];
const state = {conversation_id:1,projects:[],project_id:null,tasks:[],routines:[],artifacts:[],summary:null};
window.pywebview = {api:{
  listar_ferramentas:async()=>[{name:'spotify',description:'Buscar e controlar músicas'},{name:'file_ops',description:'Ler e editar arquivos'},{name:'web_search',description:'Pesquisar na web'}],
  escolher_arquivos:async()=>{__calls.push({action:'attach_picker'});return [];},
  iniciar: async()=>({conversas:chats,ativa_id:1,mensagens:__messages.slice(130),history_page:{offset:130,total:250}}),
  listar_conversas: async()=>chats,
  nova_conversa: async()=>{__messages=[];return {conversas:chats,ativa_id:1,mensagens:[],history_page:{offset:0,total:0}};},
  obter_opcoes_nivel_thinking:async()=>[{value:'ligado',label:'Ligado'}],
  obter_nivel_thinking:async()=>'ligado', definir_nivel_thinking:async(value)=>{__calls.push({action:'thinking',value});return true;},
  descarregar_modelo:async()=>{__calls.push({action:'model_unload'});return {ok:true,unloaded:true};},
  listar_modelos:async()=>({directory:'C:/models',errors:[],models:[{path:'C:/models/qwen.gguf',name:'Qwen',architecture:'qwen35',layers:65,context:32768,thinking_values:[false,true],selected:true}]}),
  selecionar_modelo:async(path)=>{__calls.push({action:'model_select',path});return {ok:true,model:'Qwen'};},
  abrir_pasta_modelos:async()=>true,
  status_inferencia:async()=>({model:'fixture',backend:'llamacpp',engine:'configured',requests:[{model:'fixture',status:'ok',duration_ms:1500,prompt_eval_count:100,eval_count:20,eval_duration:1e9,first_token_ms:250}]}),
  workspace:async(action,args)=>{
    __calls.push({action,args});
    let data={};
    if(action==='attachments_describe')data=args.paths.map(path=>__attachmentMeta[path]);
    if(action==='attachment'){
      data={path:'C:/fixture/'+args.name,name:args.name,kind:'image',supported:true,extension:'.png',thumbnail:'data:image/png;base64,'+args.base64};
      __attachmentMeta[data.path]=data;
    }
    if(action==='state')data=state;
    if(action==='conversation_messages'){
      const offset=args.offset??Math.max(0,__messages.length-120),limit=args.limit??120;
      data={conversation_id:args.conversation_id??1,messages:__messages.slice(offset,offset+limit),offset,total:__messages.length};
    }
    if(action==='conversation_search'){
      const offset=args.offset||0;
      const items=Array.from({length:offset?2:20},(_,i)=>({conversation_id:1,message_id:offset+i+1,message_index:i,titulo:'Search fixture',content:`Match ${offset+i}`}));
      data={items,next_offset:offset?null:20,has_more:!offset};
    }
    if(action==='conversation_relations')data={origin:null,children:[]};
    if(action==='message_locate')data={conversation_id:1,message_id:args.message_id,message_index:args.message_id-1};
    if(action==='session_save')data={saved:true,draft_blocked:false};
    if(action==='inbox_list')data={items:[],unread:0,config:{days:30,limit:100}};
    if(action==='voice_stop')data={text:'Recorded voice'};
    return {ok:true,data};
  },
  enviar_mensagem: async(text,paths=[])=>{
    __messages.push({id:__messages.length+1,role:'user',content:text,attachments:paths.map(path=>({path,name:__attachmentMeta[path]?.name||path}))});
    return new Promise((resolve,reject)=>{
      window.__finish=text=>{__messages.push({id:__messages.length+1,role:'assistant',content:text});resolve(text);};
      window.__fail=()=>reject(new Error('fixture failure'));
    });
  },
  cancelar_modo_autonomo:async()=>{window.__finish?.('Tarefa cancelada.');return true;},
  responder_confirmacao:async(id,accepted)=>{__calls.push({action:'confirmation',id,accepted});return true;},
  responder_menu:async()=>true,
  listar_acoes:async()=>[],listar_lembretes:async()=>({items:[],timezone:'America/Cuiaba'})
}};
'''


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class FrontendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), partial(QuietHandler, directory=str(ROOT / 'App/ui')))
        cls.server_thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.server_thread.start()
        cls.playwright = sync_playwright().start()
        try:
            cls.browser = cls.playwright.chromium.launch(headless=True)
        except Exception:
            cls.server.shutdown()
            cls.server.server_close()
            cls.playwright.stop()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.server_thread.join(timeout=2)

    def setUp(self):
        self.context = self.browser.new_context(viewport={'width':1440,'height':1000})
        self.addCleanup(self.context.close)
        self.page = self.context.new_page()
        self.errors = []
        self.page.on('pageerror', lambda error: self.errors.append(str(error)))
        self.page.add_init_script(BRIDGE)
        self.page.goto(f'http://127.0.0.1:{self.server.server_port}/index.html')
        self.page.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
        self.page.wait_for_function('conversaAtivaId === 1 && window.vernaWorkspace && historyOffset === 130')

    def start_generation(self):
        self.page.locator('#input').fill('Test request')
        self.page.locator('#sendBtn').click()
        self.page.wait_for_function('!!window.__finish')
        self.page.evaluate("vernaUI.onTexto({kind:'reset',request_id:'current',conversation_id:1,ui_request_id:activeTextGeneration})")

    def emit(self, text, request='current', cid=1):
        self.page.evaluate('(p)=>vernaUI.onTexto({...p,ui_request_id:activeTextGeneration})', {'kind':'delta','request_id':request,'conversation_id':cid,'text':text})
        self.page.wait_for_timeout(30)

    def test_boot_loads_only_latest_page_with_global_indices(self):
        self.assertEqual(self.page.locator('#chatScroll [data-message-index]').count(), 120)
        self.assertEqual(self.page.locator('#chatScroll [data-message-index]').first.get_attribute('data-message-index'), '130')
        self.assertEqual(self.errors, [])

    def test_at_menu_filters_inserts_tool_without_sending_and_keeps_draft(self):
        self.page.locator('#input').fill('Use @spo')
        self.page.wait_for_function('document.querySelector("#toolMentions [role=option]")?.textContent.includes("spotify")')
        self.page.locator('#input').press('Enter')
        self.assertEqual(self.page.locator('#input').input_value(),'Use @spotify ')
        self.assertTrue(self.page.locator('#toolMentions').is_hidden())
        self.assertFalse(self.page.evaluate('Boolean(window.__finish)'))
        self.assertEqual(self.errors,[])

    def test_at_menu_attach_and_keyboard_navigation(self):
        self.page.locator('#input').fill('@')
        self.page.wait_for_function('document.querySelectorAll("#toolMentions [role=option]").length===4')
        self.page.locator('#input').press('ArrowDown')
        self.page.locator('#input').press('Tab')
        self.assertEqual(self.page.locator('#input').input_value(),'@spotify ')
        self.page.locator('#input').fill('Look at @anexar')
        self.page.locator('#toolMentions [role=option]').click()
        self.page.wait_for_function('__calls.some(c=>c.action==="attach_picker")')
        self.assertEqual(self.page.locator('#input').input_value(),'Look at ')
        self.assertEqual(self.errors,[])

    def test_at_menu_dismissal_and_email_do_not_trigger(self):
        self.page.locator('#input').fill('user@example.com')
        self.assertTrue(self.page.locator('#toolMentions').is_hidden())
        self.page.locator('#input').fill('@')
        self.page.locator('#input').press('Escape')
        self.assertTrue(self.page.locator('#toolMentions').is_hidden())
        self.assertEqual(self.page.locator('#input').input_value(),'@')
        self.page.locator('#input').fill('@no_such_tool')
        self.page.wait_for_function('document.getElementById("toolMentions").textContent.includes("Nenhuma ferramenta")')
        self.page.locator('#chatScroll').click()
        self.assertTrue(self.page.locator('#toolMentions').is_hidden())
        self.assertEqual(self.errors,[])

    def test_at_menu_stays_within_composer_on_desktop_and_mobile(self):
        for width in (1440,600):
            self.page.set_viewport_size({'width':width,'height':900})
            self.page.locator('#input').fill('@')
            self.page.wait_for_function('document.querySelectorAll("#toolMentions [role=option]").length===4')
            menu=self.page.locator('#toolMentions').bounding_box()
            composer=self.page.locator('#composer').bounding_box()
            self.assertLess(abs(menu['x']-composer['x']),3)
            self.assertLess(abs(menu['width']-composer['width']),3)
            self.assertGreaterEqual(menu['y'],0)
            self.assertLessEqual(menu['x']+menu['width'],width)
        self.assertEqual(self.errors,[])

    def test_latex_formula_renders_with_local_fonts_and_accessible_math(self):
        self.page.emulate_media(reduced_motion='reduce')
        formula = r'$$V = \frac{1}{3} \times \text{Area of Base} \times \text{Height}$$'
        self.page.evaluate('(text)=>addMessage("assistant", text)', formula)
        math = self.page.locator('#chatScroll .msg-assistant').last.locator('.katex-display')
        self.assertTrue(math.is_visible())
        self.assertEqual(math.locator('annotation').text_content().strip(), formula[2:-2].strip())
        self.assertEqual(math.locator('.mfrac').count(), 1)
        self.page.evaluate('document.fonts.ready')
        self.assertTrue(self.page.evaluate('document.fonts.check("16px KaTeX_Main")'))
        self.page.locator('#chatScroll .msg-assistant').last.screenshot(path=str(ROOT/'.runtime/latex-formula.png'))
        self.assertEqual(self.errors, [])

    def test_math_preserves_markdown_code_and_ordinary_currency(self):
        text = r'''Inline $x_1^2$ and \(y = \frac{a}{b}\).

\[\begin{pmatrix}1 & 2 \\ 3 & 4\end{pmatrix}\]

`$literal$` and `$5` cost $5 and $10 each.

```latex
$$not rendered$$
```
'''
        self.page.evaluate('(text)=>addMessage("assistant", text)', text)
        bubble = self.page.locator('#chatScroll .msg-assistant').last
        self.assertEqual(bubble.locator('.katex').count(), 3)
        self.assertEqual(bubble.locator('code .katex').count(), 0)
        self.assertIn('$5 and $10', bubble.inner_text())
        self.assertEqual(bubble.locator('pre code').text_content(), '$$not rendered$$\n')
        self.assertEqual(self.errors, [])

    def test_invalid_math_and_untrusted_commands_do_not_break_chat(self):
        text = r'$$\frac{1}{$$ and $\href{javascript:alert(1)}{bad}$ <img src=x onerror="window.__mathXss=true">'
        self.page.evaluate('(text)=>addMessage("assistant", text)', text)
        bubble = self.page.locator('#chatScroll .msg-assistant').last
        self.assertGreater(bubble.locator('.katex-error').count(), 0)
        self.assertEqual(bubble.locator('[href^="javascript:"], [onerror]').count(), 0)
        self.assertFalse(self.page.evaluate('Boolean(window.__mathXss)'))
        self.assertEqual(self.errors, [])

    def test_model_selector_loads_metadata_and_applies_selection(self):
        self.page.locator('#openSettings').click()
        self.page.wait_for_function('document.getElementById("localModelSelect").options.length === 1')
        self.assertIn('65 camadas',self.page.locator('#modelMetadata').inner_text())
        self.page.locator('#applyModel').click()
        self.page.wait_for_function('document.getElementById("modelStatus").textContent.includes("escolha foi salva")')
        self.assertEqual(self.page.evaluate('__calls.filter(c=>c.action==="model_select")[0].path'),'C:/models/qwen.gguf')
        self.page.screenshot(path=str(ROOT/'.runtime/model-selector.png'),full_page=True)
        self.assertEqual(self.errors,[])

    def test_composer_menu_exposes_existing_thinking_control(self):
        self.page.locator('#toolsMenuBtn').click()
        control = self.page.locator('#toolsMenu #thinkingSelect')
        self.assertTrue(control.is_visible())
        self.assertEqual(self.page.locator('#thinkingSelect').count(), 1)
        self.page.evaluate("document.getElementById('thinkingSelect').append(new Option('Desligado','desligado'))")
        control.select_option('desligado')
        self.assertEqual(self.page.evaluate('__calls.filter(c=>c.action==="thinking").at(-1).value'), 'desligado')
        self.page.screenshot(path=str(ROOT/'.runtime/thinking-menu.png'))
        self.assertEqual(self.errors, [])

    def test_settings_can_unload_model_and_display_failure(self):
        self.page.locator('#openSettings').click()
        self.page.wait_for_function('document.getElementById("localModelSelect").options.length === 1')
        self.page.locator('#unloadModel').click()
        self.page.wait_for_function('document.getElementById("modelStatus").textContent.includes("Modelo descarregado")')
        self.assertEqual(self.page.evaluate('__calls.filter(c=>c.action==="model_unload").length'), 1)
        self.page.evaluate("pywebview.api.descarregar_modelo=async()=>({ok:false,error:'Geração ativa'})")
        self.page.locator('#unloadModel').click()
        self.page.wait_for_function('document.getElementById("modelStatus").textContent.includes("Geração ativa")')
        self.assertFalse(self.page.locator('#unloadModel').is_disabled())
        self.assertFalse(self.page.locator('#applyModel').is_disabled())
        self.assertEqual(self.errors, [])

    def test_thinking_is_visible_and_collapsible_during_generation(self):
        self.start_generation()
        self.page.evaluate("vernaUI.onPensamento({texto:'Checking the Spotify tool.'})")
        thought = self.page.locator('.thinking-stream-text')
        self.page.wait_for_function("document.querySelector('.thinking-stream-text')?.textContent.includes('Checking the Spotify tool.')")
        self.assertTrue(thought.is_visible())
        toggle = self.page.locator('.thinking-stream-summary')
        self.assertEqual(toggle.get_attribute('aria-expanded'), 'true')
        toggle.click()
        self.assertEqual(toggle.get_attribute('aria-expanded'), 'false')
        self.page.wait_for_function("getComputedStyle(document.querySelector('.thinking-stream-text')).opacity === '0'")
        toggle.click()
        self.assertEqual(toggle.get_attribute('aria-expanded'), 'true')
        self.page.wait_for_function("getComputedStyle(document.querySelector('.thinking-stream-text')).opacity === '1'")
        self.assertTrue(thought.is_visible())
        self.assertEqual(self.page.locator('.msg-stream').count(), 0)
        self.page.evaluate("window.__finish('Done')")
        self.page.wait_for_function("!document.body.classList.contains('busy')")
        self.assertEqual(self.errors, [])

    def test_completed_thinking_survives_history_refresh_and_stays_collapsible(self):
        self.start_generation()
        self.page.evaluate("""() => {
            vernaUI.onPensamento({texto:'First thought. '});
            vernaUI.onPensamento({texto:'Last thought.'});
            window.__finish('Done');
        }""")
        self.page.wait_for_function("!document.body.classList.contains('busy')")
        self.page.evaluate("carregarMensagens(__messages)")
        thought = self.page.locator('.thinking-stream-text')
        self.assertEqual(thought.text_content(), 'First thought. Last thought.')
        toggle = self.page.locator('.thinking-stream-summary')
        self.assertTrue(toggle.is_visible())
        self.assertEqual(toggle.get_attribute('aria-controls'), thought.get_attribute('id'))
        toggle.click()
        self.assertEqual(toggle.get_attribute('aria-expanded'), 'false')
        self.page.evaluate("carregarMensagens(__messages)")
        self.assertEqual(toggle.get_attribute('aria-expanded'), 'false')
        toggle.click()
        self.assertEqual(toggle.get_attribute('aria-expanded'), 'true')
        self.assertTrue(self.page.evaluate("document.querySelector('.msg-thinking').nextElementSibling.classList.contains('msg-assistant')"))
        self.page.evaluate("vernaUI.onPensamento({texto:'Late thought'})")
        self.assertEqual(thought.text_content(), 'First thought. Last thought.')
        self.assertEqual(self.page.locator('.msg-thinking').count(), 1)
        self.assertEqual(self.errors, [])

    def test_collapsed_thinking_keeps_receiving_streamed_chunks(self):
        self.start_generation()
        self.page.evaluate("vernaUI.onPensamento({texto:'First. '})")
        toggle = self.page.locator('.thinking-stream-summary')
        toggle.click()
        self.page.evaluate("vernaUI.onPensamento({texto:'Second.'})")
        self.page.wait_for_function("document.querySelector('.thinking-stream-text').textContent === 'First. Second.'")
        self.assertEqual(toggle.get_attribute('aria-expanded'), 'false')
        self.page.evaluate("window.__finish('Done')")
        self.page.wait_for_function("!document.body.classList.contains('busy')")
        toggle.click()
        self.assertEqual(toggle.get_attribute('aria-expanded'), 'true')
        self.assertEqual(self.errors, [])

    def test_tool_details_open_in_panel_follow_result_and_return_to_execution(self):
        self.page.evaluate('''() => {
            vernaUI.onToolStart({nome:'spotify',args:'{"action":"search","query":"Feitiço Anitta"}',call_id:'details-case'});
            vernaContext.open('activity');
            document.querySelector('.execution-event').open=true;
        }''')
        self.page.get_by_role('button', name='Abrir detalhes no painel', exact=True).click()
        self.assertTrue(self.page.locator('#operationDetails').is_visible())
        self.assertTrue(self.page.locator('#executionPanel').is_hidden())
        self.assertIn('Feitiço Anitta', self.page.locator('#operationDetails pre').first.text_content())
        self.page.evaluate('''vernaUI.onToolResult({nome:'spotify',call_id:'details-case',status:'returned',resultado:'<script>window.__detailsXss=true</script> found track'})''')
        self.page.wait_for_function('document.querySelector("#operationDetails pre:last-child").textContent.includes("found track")')
        self.assertEqual(self.page.locator('#operationDetails script').count(), 0)
        self.assertFalse(self.page.evaluate('!!window.__detailsXss'))
        self.page.get_by_role('button',name='Voltar à execução',exact=True).click()
        self.assertTrue(self.page.locator('#operationDetails').is_hidden())
        self.assertTrue(self.page.locator('#executionPanel').is_visible())
        self.page.evaluate('''() => {
            vernaInbox.open();
            vernaContext.operation(document.querySelector('.execution-event'));
        }''')
        self.assertTrue(self.page.locator('#operationDetails').is_visible())
        self.assertTrue(self.page.locator('#activityInbox').is_hidden())
        self.page.evaluate('''() => {
            conversaAtivaId=2;
            window.dispatchEvent(new CustomEvent('verna:conversation',{detail:{id:2}}));
            vernaContext.open('activity');
        }''')
        self.assertTrue(self.page.locator('#operationDetails').is_hidden())
        self.assertEqual(self.page.locator('#operationDetails pre').last.text_content(), '')
        self.assertTrue(self.page.locator('#executionPanel').is_visible())
        self.assertEqual(self.errors, [])

    def test_motion_only_applies_to_new_messages_and_respects_os_preference(self):
        self.assertEqual(self.page.locator('#chatScroll .msg-arriving').count(), 0)
        self.page.emulate_media(reduced_motion='no-preference')
        self.page.evaluate("addMessage('assistant', 'New arrival')")
        style = self.page.locator('.msg-arriving').evaluate('(e)=>getComputedStyle(e).animationName')
        self.assertEqual(style, 'verna-arrive')
        self.page.emulate_media(reduced_motion='reduce')
        style = self.page.locator('.msg-arriving').evaluate('(e)=>getComputedStyle(e).animationName')
        self.assertEqual(style, 'none')
        self.assertEqual(self.errors, [])

    def test_load_earlier_fetches_bounded_page(self):
        self.page.locator('#loadEarlierMessages').click()
        self.page.wait_for_function('historyOffset === 10')
        self.assertEqual(self.page.locator('#chatScroll [data-message-index]').count(), 240)
        self.assertEqual(self.page.locator('[data-message-index="10"]').get_attribute('data-message-id'), '11')
        calls = self.page.evaluate('__calls.filter(c=>c.action==="conversation_messages")')
        self.assertEqual(calls[-1]['args']['limit'], 120)
        self.assertEqual(self.errors, [])

    def test_message_navigation_awaits_history_fetch(self):
        self.page.evaluate('vernaMessages.navigate({conversation_id:1,message_index:0})')
        self.page.wait_for_function('historyOffset === 0')
        self.assertEqual(self.page.locator('[data-message-index="0"]').count(), 1)
        self.assertEqual(self.page.locator('#chatScroll [data-message-index]').count(), 250)
        self.assertEqual(self.errors, [])

    def test_recovery_restores_anchor_outside_initial_page(self):
        self.page.evaluate('''() => {
            renderedConversation=null;readingPositions.delete(1);
            carregarMensagens(__messages.slice(130), {position:{follow:false,anchor_id:5,anchor_offset:20,top:0}}, {offset:130,total:250});
        }''')
        self.page.wait_for_function('historyOffset <= 4')
        self.assertEqual(self.page.locator('[data-message-id="5"]').count(), 1)
        self.assertFalse(self.page.evaluate('followLatest'))
        self.assertEqual(self.errors, [])

    def test_stream_rejects_other_request_and_conversation(self):
        self.start_generation()
        self.emit('Hello ')
        self.emit('OLD REQUEST', request='old')
        self.emit('OTHER CONVERSATION', cid=2)
        self.page.evaluate("vernaUI.onTexto({kind:'reset',request_id:'stale',conversation_id:1,ui_request_id:-1})")
        self.emit('Hiro')
        self.assertEqual(self.page.locator('.msg-stream').inner_text(), 'Hello Hiro')
        self.assertEqual(self.errors, [])

    def test_stream_preview_treats_markup_as_text(self):
        self.start_generation()
        self.emit('<img src=x onerror="window.__xss=true"><script>window.__xss=true</script>')
        self.assertEqual(self.page.locator('.msg-stream img,.msg-stream script').count(), 0)
        self.assertFalse(self.page.evaluate('!!window.__xss'))

    def test_long_stream_batches_tokens_without_loss_and_ignores_late_cancelled_data(self):
        self.start_generation()
        text = 'ação 🎨 Blender model. ' * 5000
        self.page.evaluate('''text => {
            for(let i=0;i<text.length;i+=73) vernaUI.onTexto({kind:'delta',request_id:'current',
                conversation_id:1,ui_request_id:activeTextGeneration,text:text.slice(i,i+73)});
        }''', text)
        self.page.wait_for_function('document.querySelector(".msg-stream .bubble")?.textContent.length > 100000')
        self.assertEqual(self.page.locator('.msg-stream .bubble').text_content(), text)
        self.page.locator('#autonomoCancelBtn').click()
        self.page.wait_for_function("!document.body.classList.contains('busy')")
        self.emit('late response must not reappear')
        self.assertEqual(self.page.locator('.msg-stream').count(), 0)
        self.assertEqual(self.errors, [])

    def test_final_response_replaces_preview_once_and_syncs_ids(self):
        self.start_generation()
        self.emit('Final answer')
        self.page.evaluate("__finish('Final answer')")
        self.page.wait_for_function("!document.body.classList.contains('busy')")
        self.assertEqual(self.page.locator('.msg-stream').count(), 0)
        self.assertEqual(self.page.locator('.msg-assistant .message-content').filter(has_text='Final answer').count(), 1)
        row = self.page.locator('[data-message-index="251"]')
        self.assertEqual(row.get_attribute('data-message-id'), '252')
        self.assertEqual(self.errors, [])

    def test_cancel_clears_preview_and_unlocks_composer(self):
        self.start_generation()
        self.emit('Partial answer')
        self.page.locator('#autonomoCancelBtn').click()
        self.page.wait_for_function("!document.body.classList.contains('busy')")
        self.assertEqual(self.page.locator('.msg-stream').count(), 0)
        self.assertTrue(self.page.locator('#input').is_enabled())
        self.assertEqual(self.errors, [])

    def test_sent_image_is_visible_immediately_and_after_history_reload(self):
        self.page.evaluate('''(thumbnail) => {
          const file={path:'C:/fixture/Idle.png',name:'Idle.png',kind:'image',supported:true,
            thumbnail};
          __attachmentMeta[file.path]=file; vernaFiles.add(file);
        }''', 'data:image/png;base64,'+base64.b64encode((ROOT/'App/ui/verna-logo.png').read_bytes()).decode())
        self.page.locator('#input').fill('is this you?')
        self.page.locator('#sendBtn').click()
        image=self.page.locator('.msg-user .message-file-image img')
        image.wait_for()
        self.page.wait_for_function("document.querySelector('.message-file-image img')?.naturalWidth > 0")
        self.assertEqual(image.get_attribute('alt'),'Idle.png')
        self.assertNotIn('📎',self.page.locator('.msg-user').last.inner_text())
        self.page.evaluate("__finish('Done')")
        self.page.wait_for_function("!document.body.classList.contains('busy')")
        self.page.evaluate('carregarMensagens(__messages.slice(-2))')
        self.page.locator('.msg-user .message-file-image img').wait_for()
        self.page.set_viewport_size({'width':390,'height':844})
        if self.page.locator('#toggleSidebar').get_attribute('aria-expanded') == 'true':
            self.page.locator('#toggleSidebar').click()
        self.page.locator('.message-file-image').scroll_into_view_if_needed()
        self.page.screenshot(path=str(ROOT/'screenshots/attachment-image-mobile.png'))
        self.assertLessEqual(self.page.locator('.message-file-image').bounding_box()['width'],390)
        self.assertEqual(self.errors,[])

    def test_text_attachment_shows_literal_excerpt(self):
        self.page.evaluate('''() => {
          const file={path:'C:/fixture/message.txt',name:'message.txt',kind:'text',supported:true,
            text_preview:'<script>alert(1)</script>\\nO texto que colei'};
          vernaFiles.add(file);
        }''')
        self.page.locator('#input').fill('Leia isso')
        self.page.locator('#sendBtn').click()
        text=self.page.locator('.message-file-text pre')
        self.assertIn('O texto que colei',text.inner_text())
        self.assertIn('<script>',text.inner_text())
        self.assertEqual(self.page.locator('.message-file-text script').count(),0)
        self.assertEqual(self.page.locator('.message-file-image').count(),0)
        self.page.evaluate("__finish('Done')")
        self.page.wait_for_function("!document.body.classList.contains('busy')")
        self.assertEqual(self.page.locator('#attachChips .attach-chip').count(),0)

    def test_pasted_plain_text_remains_visible_text_without_file_card(self):
        self.context.grant_permissions(['clipboard-read','clipboard-write'])
        self.page.evaluate("navigator.clipboard.writeText('Texto que eu colei\\nSegunda linha')")
        self.page.locator('#input').focus()
        self.page.keyboard.press('Control+v')
        self.page.wait_for_function("document.querySelector('#input').value.includes('Segunda linha')")
        self.page.locator('#sendBtn').click()
        self.assertIn('Texto que eu colei',self.page.locator('.msg-user').last.inner_text())
        self.assertEqual(self.page.locator('.message-files').count(),0)
        self.page.evaluate("__finish('Done')")
        self.page.wait_for_function("!document.body.classList.contains('busy')")

    def test_pasted_image_becomes_image_preview_in_sent_message(self):
        self.page.evaluate('''async (data) => {
          const blob=await (await fetch(data)).blob();
          const clipboard=new DataTransfer();
          clipboard.items.add(new File([blob],'pasted.png',{type:'image/png'}));
          document.querySelector('#input').dispatchEvent(new ClipboardEvent('paste',{clipboardData:clipboard,bubbles:true,cancelable:true}));
        }''','data:image/png;base64,'+base64.b64encode((ROOT/'App/ui/verna-logo.png').read_bytes()).decode())
        self.page.locator('#attachChips .attach-thumbnail').wait_for()
        self.page.locator('#sendBtn').click()
        self.page.locator('.msg-user .message-file-image img').wait_for()
        self.assertEqual(self.page.locator('.msg-user .message-file-label').inner_text(),'pasted.png')
        self.page.evaluate("__finish('Done')")
        self.page.wait_for_function("!document.body.classList.contains('busy')")
        self.assertEqual(self.errors,[])

    def test_saved_missing_attachment_keeps_clickable_filename(self):
        self.page.evaluate("carregarMensagens([{id:777,role:'user',content:'Arquivo antigo',attachments:[{path:'C:/missing.png',name:'missing.png'}]}])")
        self.assertEqual(self.page.locator('.message-file-label').inner_text(),'missing.png')
        self.assertEqual(self.errors,[])

    def test_ctrl_s_stops_and_keeps_next_message_draft(self):
        self.start_generation()
        self.emit('Partial answer')
        self.page.locator('#input').fill('Continue from there')
        self.page.keyboard.press('Control+s')
        self.page.wait_for_function("!document.body.classList.contains('busy')")
        self.assertEqual(self.page.locator('#input').input_value(), 'Continue from there')
        self.assertTrue(self.page.locator('#sendBtn').is_enabled())
        self.assertEqual(self.errors, [])

    def test_context_uses_server_counts_and_configured_limit(self):
        self.start_generation()
        self.page.evaluate("vernaUI.onTexto({kind:'context',used:120,maximum:4096,conversation_id:1,ui_request_id:activeTextGeneration})")
        self.assertEqual(self.page.locator('#contextUsage').inner_text(), 'ctx 120/4096 | 2.9%')
        self.page.evaluate("__finish('Done')")
        self.page.wait_for_function("!document.body.classList.contains('busy')")
        self.assertIn('120/4096', self.page.locator('#contextUsage').inner_text())

    def test_failed_generation_clears_preview(self):
        self.start_generation()
        self.emit('Partial answer')
        self.page.evaluate('__fail()')
        self.page.wait_for_function("!document.body.classList.contains('busy')")
        self.assertEqual(self.page.locator('.msg-stream').count(), 0)
        self.assertTrue(self.page.locator('#sendBtn').is_enabled())

    def test_confirmation_shows_exact_content_and_expires_matching_id(self):
        self.page.evaluate("vernaUI.onConfirmNeeded({id:7,nome:'write_file',args:{path:'C:/project/report.md',conteudo:'<script>bad()</script>'},conversation_id:1,task_id:'task'})")
        self.assertIn('<script>bad()</script>', self.page.locator('#confirmArgs').inner_text())
        self.assertEqual(self.page.locator('#confirmArgs script').count(), 0)
        self.page.evaluate('vernaUI.onConfirmExpired(6)')
        self.assertTrue(self.page.locator('#confirmOverlay').is_visible())
        self.page.evaluate('vernaUI.onConfirmExpired(7)')
        self.assertTrue(self.page.locator('#confirmOverlay').is_hidden())

    def test_search_loads_next_page(self):
        self.page.locator('#convSearch').fill('fixture')
        self.page.locator('#sidebarSearchMore').wait_for()
        self.assertEqual(self.page.locator('.search-content-result').count(), 20)
        self.page.locator('#sidebarSearchMore').click()
        self.page.wait_for_function('document.querySelectorAll(".search-content-result").length===22')
        self.assertEqual(self.page.locator('#sidebarSearchMore').count(), 0)
        self.assertEqual(self.errors, [])

    def test_command_palette_paginates_and_escape_closes(self):
        self.page.keyboard.press('Control+k')
        self.page.locator('#commandQuery').fill('fixture')
        self.page.locator('#commandSearchMore').wait_for()
        self.page.locator('#commandSearchMore').click()
        self.page.wait_for_function('!document.querySelector("#commandSearchMore")')
        self.assertGreaterEqual(self.page.locator('#commandResults [role="option"]').count(), 22)
        self.page.keyboard.press('Escape')
        self.assertFalse(self.page.locator('#commandPalette').is_visible())
        self.assertEqual(self.errors, [])

    def test_small_viewport_and_stream_screenshot(self):
        self.page.set_viewport_size({'width':480,'height':800})
        self.page.locator('#toggleSidebar').click()
        self.start_generation()
        self.emit('Texto recebido em tempo real.\nSegunda linha da resposta.')
        self.assertTrue(self.page.locator('.msg-stream').is_visible())
        out = ROOT / '.runtime/quality'
        out.mkdir(parents=True, exist_ok=True)
        self.page.screenshot(path=str(out / 'frontend-stream-mobile.png'), full_page=True)
        self.assertEqual(self.errors, [])

    def test_new_chat_welcome_fills_prompt_without_sending(self):
        self.page.locator('#convNewBtn').click()
        welcome = self.page.locator('#chatWelcome')
        welcome.wait_for(state='visible')
        self.assertEqual(welcome.locator('[data-prompt]').count(), 3)
        welcome.locator('[data-prompt]').first.click()
        self.assertIn('plano de ação', self.page.locator('#input').input_value())
        self.assertEqual(self.page.locator('.msg').count(), 0)
        self.assertFalse(self.page.evaluate("document.body.classList.contains('busy')"))
        self.page.locator('#input').fill('Keep my draft')
        welcome.locator('[data-prompt]').last.click()
        self.assertEqual(self.page.locator('#input').input_value(), 'Keep my draft')
        self.page.locator('#sendBtn').click()
        self.page.wait_for_function('!!window.__finish')
        self.assertTrue(welcome.is_hidden())
        self.page.evaluate("__finish('Done')")
        self.page.wait_for_function("!document.body.classList.contains('busy')")
        self.assertEqual(self.errors, [])

    def test_settings_page_keeps_chat_and_generation_mounted(self):
        self.start_generation()
        self.emit('Streaming before settings. ')
        count = self.page.locator('[data-message-index]').count()
        self.page.locator('#settingsPageTab').click()
        self.assertTrue(self.page.locator('#settingsPage').is_visible())
        self.assertEqual(self.page.locator('#settingsPageTab').get_attribute('aria-pressed'), 'true')
        self.assertTrue(self.page.locator('#conversationView').is_hidden())
        self.assertTrue(self.page.evaluate("document.getElementById('settingsPage').contains(document.getElementById('themePreference'))"))
        self.assertIn('Georgia', self.page.locator('#settingsTitle').evaluate('(node) => getComputedStyle(node).fontFamily'))
        self.assertTrue(self.page.locator('#thinkingSelect').is_hidden())
        self.assertEqual(self.page.locator('#thinkingSelect').count(), 1)
        self.emit('Streaming inside settings.')
        self.page.evaluate("__finish('Completed while changing preferences')")
        self.page.wait_for_function("!document.body.classList.contains('busy')")
        self.page.keyboard.press('Escape')
        self.assertTrue(self.page.locator('#conversationView').is_visible())
        self.assertEqual(self.page.locator('[data-message-index]').count(), count + 1)
        self.assertEqual(self.page.locator('.message-content').filter(has_text='Completed while changing preferences').count(), 1)
        self.assertEqual(self.page.locator('#settingsPageTab').get_attribute('aria-pressed'), 'false')
        self.assertEqual(self.errors, [])

    def test_appearance_preferences_apply_persist_and_reset_independently(self):
        self.page.locator('#openSettings').click()
        self.page.locator('#themePreference').select_option('sepia')
        self.page.locator('#fontPreference').select_option('serif')
        self.page.locator('#scalePreference').select_option('120')
        self.page.locator('#widthPreference').select_option('focused')
        self.assertEqual(self.page.locator('html').get_attribute('data-theme'), 'sepia')
        self.assertEqual(self.page.evaluate('getComputedStyle(document.documentElement).fontSize'), '19.2px')
        self.assertIn('Georgia', self.page.evaluate('getComputedStyle(document.body).fontFamily'))
        self.page.reload()
        self.page.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
        self.page.wait_for_function('historyOffset === 130')
        self.page.locator('#settingsPageTab').click()
        for control, expected in [('themePreference', 'sepia'), ('fontPreference', 'serif'), ('scalePreference', '120'), ('widthPreference', 'focused')]:
            self.assertEqual(self.page.locator('#' + control).input_value(), expected)
        self.page.evaluate("localStorage.setItem('unrelated.preference', 'preserved')")
        self.page.locator('#resetAppearance').click()
        self.assertEqual(self.page.locator('#themePreference').input_value(), 'system')
        self.assertEqual(self.page.locator('#scalePreference').input_value(), '100')
        self.assertEqual(self.page.evaluate("localStorage.getItem('unrelated.preference')"), 'preserved')
        self.assertEqual(self.page.locator('[data-message-index]').count(), 120)
        self.assertEqual(self.errors, [])

    def test_system_theme_follows_os_but_explicit_theme_does_not(self):
        self.page.emulate_media(color_scheme='dark')
        self.page.wait_for_function("document.documentElement.dataset.theme === 'dark'")
        self.page.emulate_media(color_scheme='light')
        self.page.wait_for_function("document.documentElement.dataset.theme === 'light'")
        self.page.locator('#settingsPageTab').click()
        self.page.locator('#themePreference').select_option('sepia')
        self.page.emulate_media(color_scheme='dark')
        self.assertEqual(self.page.locator('html').get_attribute('data-theme'), 'sepia')
        self.assertEqual(self.errors, [])

    def test_malformed_preferences_fall_back_to_safe_defaults(self):
        self.page.evaluate("localStorage.setItem('verna.appearance', JSON.stringify({theme:'invalid',font:123,scale:'900',width:null}))")
        self.page.reload()
        self.page.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
        self.page.wait_for_function('historyOffset === 130')
        self.page.locator('#settingsPageTab').click()
        self.assertEqual(self.page.locator('#scalePreference').input_value(), '100')
        self.assertEqual(self.page.locator('#fontPreference').input_value(), 'system')
        self.assertEqual(self.errors, [])

    def test_appearance_handles_unavailable_storage(self):
        self.page.add_init_script("Object.defineProperty(Storage.prototype, 'setItem', {value(){throw new Error('Storage blocked')}})")
        self.page.reload()
        self.page.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
        self.page.wait_for_function('historyOffset === 130')
        self.page.locator('#settingsPageTab').click()
        self.page.locator('#themePreference').select_option('sepia')
        self.assertEqual(self.page.locator('html').get_attribute('data-theme'), 'sepia')
        self.assertIn('apenas nesta sessão', self.page.locator('#appearanceSaveStatus').inner_text())
        self.assertEqual(self.errors, [])

    def test_new_chat_and_settings_fit_mobile_at_large_scale(self):
        self.page.set_viewport_size({'width': 480, 'height': 800})
        self.page.locator('#convNewBtn').click()
        self.page.locator('#chatWelcome').wait_for(state='visible')
        self.page.locator('#toggleSidebar').click()
        self.page.locator('#settingsPageTab').click()
        self.page.locator('#scalePreference').select_option('120')
        self.assertTrue(self.page.locator('#themePreference').is_visible())
        self.assertTrue(self.page.evaluate("document.getElementById('settingsPage').scrollWidth <= document.getElementById('settingsPage').clientWidth"))
        out = ROOT / '.runtime/quality'
        out.mkdir(parents=True, exist_ok=True)
        self.page.screenshot(path=str(out / 'settings-mobile.png'), animations='disabled')
        self.page.locator('#chatPageTab').click()
        self.assertTrue(self.page.locator('#chatWelcome').is_visible())
        self.assertTrue(self.page.evaluate("chatScroll.scrollWidth <= chatScroll.clientWidth"))
        self.assertTrue(self.page.locator('#sendBtn').is_visible())
        self.assertEqual(self.errors, [])

    def test_welcome_and_settings_desktop_screenshots(self):
        self.page.locator('#convNewBtn').click()
        self.page.locator('#chatWelcome').wait_for(state='visible')
        self.page.locator('#settingsPageTab').click()
        self.page.locator('#themePreference').select_option('dark')
        self.page.locator('#chatPageTab').click()
        self.assertTrue(self.page.locator('#chatWelcome').is_visible())
        self.assertTrue(self.page.locator('#themePreference').is_hidden())
        out = ROOT / '.runtime/quality'
        out.mkdir(parents=True, exist_ok=True)
        self.page.screenshot(path=str(out / 'welcome-desktop.png'), animations='disabled')
        self.page.locator('#settingsPageTab').click()
        self.page.screenshot(path=str(out / 'settings-desktop.png'), animations='disabled')
        self.assertEqual(self.errors, [])

    def test_logo_uses_theme_color_and_larger_dimensions(self):
        expected = {'dark': 'rgb(172, 186, 250)', 'light': 'rgb(78, 94, 163)', 'sepia': 'rgb(134, 96, 60)'}
        for theme, color in expected.items():
            self.page.evaluate('(theme) => vernaAppearance.set({theme})', theme)
            for selector in ['.brand-logo', '.boot-logo']:
                self.assertEqual(self.page.locator(selector).evaluate('(node) => getComputedStyle(node).backgroundColor'), color)
                self.assertIn('verna-logo.png', self.page.locator(selector).evaluate('(node) => getComputedStyle(node).maskImage'))
        self.assertEqual(self.page.locator('.brand-logo').get_attribute('aria-label'), 'Verna')
        self.assertGreaterEqual(self.page.locator('.brand-logo').bounding_box()['width'], 40)
        self.assertEqual(self.errors, [])

    def test_composer_icons_are_accessible_and_plus_has_its_own_size(self):
        for control, label in [('toolsMenuBtn', 'Anexos e modos'), ('screenBtn', 'Capturar tela'), ('voiceBtn', 'Gravar mensagem'), ('sendBtn', 'Enviar mensagem')]:
            button = self.page.locator('#' + control)
            self.assertEqual(button.get_attribute('aria-label'), label)
            self.assertEqual(button.get_attribute('title'), label)
            self.assertEqual(button.locator('svg').count(), 1)
            self.assertEqual(button.locator('svg').get_attribute('aria-hidden'), 'true')
            self.assertGreaterEqual(button.bounding_box()['width'], 44)
            self.assertGreaterEqual(button.bounding_box()['height'], 44)
        send = self.page.locator('#sendBtn').bounding_box()
        self.assertAlmostEqual(send['width'], send['height'], delta=1)
        plus = self.page.locator('#toolsMenuBtn svg').bounding_box()
        self.assertGreaterEqual(plus['width'], 24)
        self.assertGreaterEqual(plus['height'], 24)
        self.page.locator('#toolsMenuBtn').click()
        self.assertEqual(self.page.locator('#toolsMenuBtn').get_attribute('aria-expanded'), 'true')
        self.assertTrue(self.page.locator('#toolsMenu').is_visible())
        self.page.keyboard.press('Escape')
        self.assertTrue(self.page.locator('#toolsMenu').is_hidden())
        self.start_generation()
        self.page.evaluate("__finish('Done')")
        self.page.wait_for_function("!document.body.classList.contains('busy')")
        self.assertEqual(self.page.locator('#sendBtn svg').count(), 1)
        self.assertEqual(self.page.locator('#sendBtn').get_attribute('aria-label'), 'Enviar mensagem')
        self.assertEqual(self.errors, [])

    def test_voice_icon_and_labels_follow_recording_and_transcription(self):
        self.page.locator('#voiceBtn').click()
        self.page.wait_for_function("document.getElementById('voiceBtn').getAttribute('aria-label') === 'Parar gravação'")
        self.assertEqual(self.page.locator('#voiceBtn').get_attribute('aria-pressed'), 'true')
        self.assertEqual(self.page.locator('#voiceBtn svg').count(), 1)
        self.page.locator('#voiceBtn').click()
        self.page.wait_for_function("document.getElementById('voiceBtn').getAttribute('aria-label') === 'Gravar mensagem'")
        self.assertEqual(self.page.locator('#voiceBtn').get_attribute('aria-pressed'), 'false')
        self.assertEqual(self.page.locator('#voiceBtn').get_attribute('aria-busy'), 'false')
        self.assertEqual(self.page.locator('#voiceBtn svg').count(), 1)
        self.assertEqual(self.page.locator('#input').input_value(), 'Recorded voice')
        self.assertEqual(self.errors, [])

    def test_project_dropdown_options_follow_theme_and_keep_keyboard_navigation(self):
        dropdown = self.page.locator('#projectFilter')
        expected = {'dark': 'rgb(30, 34, 41)', 'light': 'rgb(241, 240, 237)', 'sepia': 'rgb(236, 227, 212)'}
        for theme, color in expected.items():
            self.page.evaluate('(theme) => vernaAppearance.set({theme})', theme)
            self.assertEqual(dropdown.locator('option').last.evaluate('(node) => getComputedStyle(node).backgroundColor'), color)
            if self.page.evaluate("CSS.supports('appearance', 'base-select')"):
                self.assertEqual(dropdown.evaluate("(node) => getComputedStyle(node, '::picker(select)').backgroundColor"), color)
        dropdown.click()
        self.page.keyboard.press('End')
        self.page.keyboard.press('Enter')
        self.assertEqual(dropdown.input_value(), '')
        self.assertEqual(self.errors, [])

    def test_composer_and_dropdown_theme_screenshots(self):
        self.page.locator('#convNewBtn').click()
        self.page.locator('#chatWelcome').wait_for(state='visible')
        out = ROOT / '.runtime/quality'
        out.mkdir(parents=True, exist_ok=True)
        for theme in ['dark', 'light', 'sepia']:
            self.page.evaluate('(theme) => vernaAppearance.set({theme})', theme)
            self.page.locator('#input').focus()
            self.page.screenshot(path=str(out / f'icons-logo-{theme}.png'), animations='disabled')
            if self.page.evaluate("CSS.supports('appearance', 'base-select')"):
                self.page.locator('#projectFilter').click()
                self.page.screenshot(path=str(out / f'project-dropdown-{theme}.png'), animations='disabled')
                self.page.keyboard.press('Escape')
        self.page.set_viewport_size({'width': 480, 'height': 800})
        self.page.locator('#toggleSidebar').click()
        self.page.evaluate("vernaAppearance.set({scale:'120'})")
        self.assertTrue(self.page.evaluate("document.getElementById('composer').scrollWidth <= document.getElementById('composer').clientWidth"))
        for control in ['toolsMenuBtn', 'screenBtn', 'voiceBtn', 'sendBtn']:
            self.assertTrue(self.page.locator('#' + control).is_visible())
        self.page.evaluate('new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
        self.assertEqual(self.page.evaluate('chatScroll.scrollTop'), 0)
        self.assertLess(self.page.locator('#composer').bounding_box()['height'], 150)
        plus = self.page.locator('#toolsMenuBtn').bounding_box()
        text = self.page.locator('#input').bounding_box()
        self.assertAlmostEqual(plus['y'], text['y'], delta=5)
        self.page.screenshot(path=str(out / 'composer-icons-mobile.png'), animations='disabled')
        self.assertEqual(self.errors, [])

    def test_inference_panel_displays_measured_request_values(self):
        self.page.locator('#openInference').click()
        self.page.wait_for_function('document.getElementById("inferenceMetrics").textContent.includes("100 / 20")')
        self.assertIn('250 ms', self.page.locator('#inferenceMetrics').inner_text())
        self.assertIn('Motor llama.cpp', self.page.locator('#inferenceMetrics').inner_text())
        self.assertIn('carregamento sob demanda', self.page.locator('#inferenceMetrics').inner_text())
        self.assertIn('20.00', self.page.locator('#inferenceMetrics').inner_text())

    def test_inference_panel_shows_runtime_context_quantization_and_memory(self):
        self.page.evaluate('''() => {
          const original=pywebview.api.status_inferencia;
          pywebview.api.status_inferencia=async()=>({...await original(),
            runtime:{loaded:true,context_window:32768,quantization:'Q4_K_M',runner_ram:2147483648},
            memory:{ram_used:8589934592,ram_total:34359738368,vram_used:0,vram_total:17179869184}});
        }''')
        self.page.locator('#openInference').click()
        self.page.wait_for_function('document.getElementById("inferenceMetrics").textContent.includes("Q4_K_M")')
        metrics=self.page.locator('#inferenceMetrics').inner_text()
        for expected in ('32768 tokens','Q4_K_M','8.00 GiB','32.00 GiB','0.00 GiB','16.00 GiB','2.00 GiB','Carregado'):
            self.assertIn(expected,metrics)
        self.assertEqual(self.errors,[])
        self.assertEqual(self.errors, [])


if __name__ == '__main__':
    unittest.main()
