/* An additional view of existing task references, not a second execution log. */
(() => {
  const el=id=>document.getElementById(id), node=(tag,text)=>Object.assign(document.createElement(tag),{textContent:text});
  const slot=el('contextActivity'),panel=document.createElement('section');panel.id='activityInbox';panel.hidden=true;
  const nav=document.createElement('nav');nav.className='activity-subviews';nav.setAttribute('aria-label','Visualização de atividade');
  const execution=node('button','Execução'),inbox=node('button','Caixa de entrada');execution.type=inbox.type='button';nav.append(execution,inbox);execution.setAttribute('aria-pressed','true');inbox.setAttribute('aria-pressed','false');slot.prepend(nav);slot.append(panel);
  let ticket=0,timer=null;
  function choose(show){window.dispatchEvent(new Event('verna:operation-close'));panel.hidden=!show;el('executionPanel').hidden=show;execution.setAttribute('aria-pressed',String(!show));inbox.setAttribute('aria-pressed',String(show));if(show)refresh();}
  window.addEventListener('verna:activity-operation',()=>{panel.hidden=true;execution.setAttribute('aria-pressed','false');inbox.setAttribute('aria-pressed','false');});
  execution.onclick=()=>choose(false);inbox.onclick=()=>choose(true);
  function button(text,run){const b=node('button',text);b.type='button';b.onclick=async()=>{b.disabled=true;try{await run();}catch(e){vernaWorkspace.toast(e.message,{type:'error'});}finally{b.disabled=false;}};return b;}
  async function mutate(item,action){await vernaWorkspace.call('inbox_update',{task_id:item.task_id,revision:item.revision,action});await refresh();}
  async function refresh(){
    if(!window.pywebview?.api?.workspace)return;
    const version=++ticket;
    try{
      const result=await vernaWorkspace.call('inbox_list');
      if(version!==ticket||!result?.items)return;
      el('inboxCount').textContent=result.unread?`· ${result.unread} não visto(s)`:'';
      if(panel.hidden)return;
      panel.replaceChildren(node('p','Referências a resultados e falhas. Detalhes completos permanecem em Tarefas e Ações.'));
      panel.append(button('Atualizar',refresh));
      const options=document.createElement('details');options.append(node('summary','Retenção'));
      const days=document.createElement('select');days.setAttribute('aria-label','Retenção em dias');
      for(const n of [7,30,90,365])days.append(new Option(`${n} dias`,String(n)));days.value=String(result.config.days);
      const count=document.createElement('select');count.setAttribute('aria-label','Limite de eventos');
      for(const n of [50,100,200,500])count.append(new Option(`Até ${n} eventos`,String(n)));count.value=String(result.config.limit);
      const save=async()=>{await vernaWorkspace.call('inbox_config',{days:Number(days.value),limit:Number(count.value)});await refresh();};
      options.append(days,count,button('Salvar retenção',save));panel.append(options);
      if(!result.items.length)panel.append(node('p','Nenhum resultado pendente de consulta.'));
      const labels={completed:'Concluída',incomplete:'Incompleta',error:'Falhou',interrupted:'Interrompida',cancelled:'Cancelada'};
      for(const item of result.items){
        const card=document.createElement('article');card.className='inbox-item';card.dataset.task=item.task_id;
        card.append(node('strong',`${item.seen?'Visto':'Não visto'} · ${labels[item.status]||item.status}`),node('p',item.title),node('small',new Date(item.at*1000).toLocaleString('pt-BR')));
        if(item.conversation_available)card.append(button('Abrir conversa',async()=>{await mutate(item,'seen');await selecionarConversa(item.conversation_id);}));
        card.append(button('Abrir operação',async()=>{await mutate(item,'seen');await vernaWorkspace.open('tasks');const target=[...el('workspaceContent').querySelectorAll('details')].find(d=>d.dataset.id===item.task_id);if(target){target.open=true;target.scrollIntoView({block:'nearest'});}}),button(item.seen?'Visto':'Marcar como visto',()=>mutate(item,'seen')),button('Dispensar',()=>mutate(item,'dismiss')));
        panel.append(card);
      }
    }catch(e){if(!panel.hidden){panel.replaceChildren(node('p','Não foi possível carregar a caixa de entrada.'),button('Tentar novamente',refresh));}}
  }
  el('openInbox').onclick=()=>{vernaContext.open('activity');choose(true);};
  window.addEventListener('pywebviewready',refresh);
  window.addEventListener('verna:request-finished',()=>{clearTimeout(timer);timer=setTimeout(refresh,400);});
  window.vernaInbox={open:()=>el('openInbox').click(),execution:()=>choose(false),refresh};
})();
