/* Opt-in, bounded and content-free. No observers, polling or persisted telemetry. */
(() => {
  let enabled=false;const counts={},timings=[],errors=[];
  const labels=new Set(['history-render','conversation-switch','command-dispatch','context-panel']);
  const components=new Set(['message-row','markdown','conversation-list','attachment-list']);
  const sources=new Set(['app.js','workspace.js','redesign.js','workbench.js','productivity.js','layouts.js','message-interaction.js','session-recovery.js','contextual-attachments.js','activity-inbox.js','ui-diagnostics.js']);
  const node=(tag,text)=>Object.assign(document.createElement(tag),{textContent:text});
  const panel=document.createElement('dialog');panel.id='uiDiagnostics';panel.className='workspace-panel';panel.setAttribute('aria-label','Diagnóstico da interface');
  const header=document.createElement('header');header.append(node('h2','Diagnóstico da interface'));
  const close=node('button','Fechar');close.type='button';close.onclick=()=>panel.close();header.append(close);panel.append(header);
  const label=document.createElement('label'),checkbox=document.createElement('input');checkbox.type='checkbox';checkbox.id='enableUIDiagnostics';label.append(checkbox,document.createTextNode(' Ativar diagnóstico nesta sessão'));panel.append(label);
  panel.append(node('p','Contagens aproximam chamadas aos renderizadores. Tempos incluem o próximo frame da interface. Despacho de comando não mede a conclusão do modelo. Mensagens e detalhes de exceções não são coletados.'));
  const output=document.createElement('pre');output.id='uiDiagnosticReport';
  function report(){return {version:'ui-4',enabled,viewport:{width:innerWidth,height:innerHeight,scale:devicePixelRatio},counts:{...counts},timings:timings.slice(),errors:errors.slice(),slow_threshold_ms:50};}
  function render(){output.textContent=JSON.stringify(report(),null,2);}
  checkbox.onchange=()=>{enabled=checkbox.checked;render();};
  const buttons=document.createElement('div');buttons.className='activity-buttons';
  const refresh=node('button','Atualizar'),copy=node('button','Copiar relatório sanitizado'),clear=node('button','Limpar diagnóstico');
  for(const b of [refresh,copy,clear])b.type='button';
  refresh.onclick=render;copy.onclick=()=>vernaWorkspace.copy(JSON.stringify(report(),null,2));
  clear.onclick=()=>{for(const key of Object.keys(counts))delete counts[key];timings.length=errors.length=0;render();};
  buttons.append(refresh,copy,clear);panel.append(buttons,output);document.body.append(panel);
  document.getElementById('openUIDiagnostics').onclick=()=>{render();panel.showModal();};
  function capture(event,kind){
    if(!enabled)return;
    const raw=String(event.filename||'').split(/[\\/]/).at(-1);
    const type=event.error?.name||event.reason?.name||'Error';
    errors.push({kind,type:['Error','TypeError','RangeError','ReferenceError','SyntaxError','URIError'].includes(type)?type:'Error',source:sources.has(raw)?raw:'external',line:Number(event.lineno)||null});
    if(errors.length>50)errors.shift();
  }
  window.addEventListener('error',event=>capture(event,'frontend-error'));
  window.addEventListener('unhandledrejection',event=>capture(event,'unhandled-rejection'));
  window.vernaDiagnostics={
    enable(value){enabled=!!value;checkbox.checked=enabled;},
    count(component){if(enabled&&components.has(component))counts[component]=(counts[component]||0)+1;},
    start(label){return enabled&&labels.has(label)?{label,at:performance.now()}:null;},
    end(token){if(!enabled||!token)return;requestAnimationFrame(()=>{if(!enabled)return;const ms=performance.now()-token.at;timings.push({label:token.label,ms:Math.round(ms*100)/100,slow:ms>50});if(timings.length>200)timings.shift();});},
    report
  };
})();
