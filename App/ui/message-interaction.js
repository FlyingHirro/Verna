/* Stable message navigation extends existing search and contextual actions. */
(() => {
  let navigation = 0;
  function decorate(row) {
    const menu = row.querySelector('.message-menu-items');
    if (!menu || menu.querySelector('[data-message-link]')) return;
    const link = document.createElement('button'); link.type = 'button'; link.dataset.messageLink = 'true'; link.textContent = 'Copiar link da mensagem';
    function update() { link.disabled = !row.dataset.messageId; link.title = link.disabled ? 'Disponível após a mensagem ser salva' : 'Link local para esta instalação da Verna'; }
    update();
    link.onclick = async () => {
      await vernaWorkspace.copy(`verna://conversation/${row.dataset.conversationId}/message/${row.dataset.messageId}`);
      row.querySelector('.message-menu').open = false;
    };
    menu.append(link);
    const branch=document.createElement('button');branch.type='button';branch.dataset.messageBranch='true';branch.textContent='Criar ramificação a partir daqui';
    const refresh=()=>{update();branch.disabled=!row.dataset.messageId||document.body.classList.contains('busy');};
    branch.onclick=async()=>{
      branch.disabled=true;
      try{
        await window.vernaSession?.flush();
        const result=await vernaWorkspace.call('conversation_branch',{message_id:Number(row.dataset.messageId)});
        row.querySelector('.message-menu').open=false;
        await selecionarConversa(result.conversation_id);
        if(result.warning)vernaWorkspace.toast(result.warning,{type:'warning'});
        else vernaWorkspace.toast('Ramificação criada. A conversa original foi preservada.',{type:'success'});
      }catch(e){vernaWorkspace.toast(e.message,{type:'error'});}finally{refresh();}
    };
    menu.append(branch);refresh();row._updateMessageActions=refresh;
  }
  window.addEventListener('verna:message', event => decorate(event.detail.row));
  async function sync() {
    if (!window.pywebview?.api?.workspace) return;
    const cid = conversaAtivaId;
    try {
      const pending = [...chatScroll.querySelectorAll('[data-message-index]')].filter(row=>!row.dataset.messageId);
      if (!pending.length) return;
      const offset = Math.min(...pending.map(row=>Number(row.dataset.messageIndex)));
      const result = await vernaWorkspace.call('conversation_messages', {offset,limit:200});
      if (cid !== conversaAtivaId || result?.conversation_id !== cid) return;
      for (const row of chatScroll.querySelectorAll('[data-message-index]')) {
        const message = result.messages[Number(row.dataset.messageIndex) - result.offset];
        if (message?.id != null) { row.dataset.messageId = message.id; row._updateMessageActions?.(); window.vernaFiles?.references(row,message.attachments); }
      }
    } catch { /* Message persistence is independent of navigation decoration. */ }
  }
  async function navigate(match) {
    if (document.body.classList.contains('busy')) { vernaWorkspace.toast('Aguarde ou interrompa a geração antes de trocar de mensagem.', {type:'warning'}); return; }
    const ticket = ++navigation;
    if (match.conversation_id !== conversaAtivaId) await selecionarConversa(match.conversation_id);
    if (ticket !== navigation) return;
    await vernaHistory.reveal(match.message_index);
    const row = chatScroll.querySelector(`[data-message-index="${Number(match.message_index)}"]`);
    if (!row) throw new Error('A mensagem não está disponível no histórico carregado.');
    followLatest = false; row.tabIndex = -1; row.focus({preventScroll:true}); row.scrollIntoView({block:'center',behavior:'auto'});
    document.getElementById('jumpToLatest').hidden = false;
    row.classList.add('message-located'); setTimeout(()=>row.classList.remove('message-located'),2500);
  }
  async function openLink(value) {
    const match = /^verna:\/\/conversation\/(\d+)\/message\/(\d+)$/.exec(String(value).trim());
    if (!match) throw new Error('Use um link local de mensagem da Verna.');
    const target = await vernaWorkspace.call('message_locate',{message_id:Number(match[2])});
    if (target.conversation_id !== Number(match[1])) throw new Error('O link não corresponde à conversa.');
    await navigate(target);
  }
  const button = document.createElement('button'); button.type = 'button'; button.textContent = 'Abrir link de mensagem'; button.id = 'openMessageLink';
  button.onclick = async () => { const value = prompt('Cole o link local da mensagem'); if(value)try{await openLink(value);}catch(e){vernaWorkspace.toast(e.message,{type:'error'});} };
  document.querySelector('.rail-settings').append(button);
  document.addEventListener('click',e=>{const a=e.target.closest('a[href^="verna:"]');if(a){e.preventDefault();openLink(a.getAttribute('href')).catch(err=>vernaWorkspace.toast(err.message,{type:'error'}));}});
  window.vernaMessages={navigate,sync,openLink};
  const relations=document.createElement('details');relations.id='branchRelations';relations.hidden=true;
  document.querySelector('.chat-header').after(relations);
  let relationVersion=0;
  window.addEventListener('verna:conversation',async()=>{
    const ticket=++relationVersion;relations.replaceChildren();relations.hidden=true;
    if(!window.pywebview?.api?.workspace)return;
    try{
      const result=await vernaWorkspace.call('conversation_relations');
      if(ticket!==relationVersion||!result?.origin&&!result?.children?.length)return;
      const summary=document.createElement('summary');summary.textContent=result.origin?`Ramificação de ${result.origin.source_title}`:`${result.children.length} ramificação(ões)`;relations.append(summary);
      const button=(text,run)=>{const b=document.createElement('button');b.type='button';b.textContent=text;b.onclick=()=>run().catch(e=>vernaWorkspace.toast(e.message,{type:'error'}));return b;};
      if(result.origin){const o=result.origin;if(o.source_available)relations.append(button('Abrir mensagem de origem',()=>openLink(`verna://conversation/${o.source_conversation_id}/message/${o.source_message_id}`)));else relations.append(document.createTextNode('A conversa de origem foi removida.'));}
      for(const child of result.children||[])relations.append(button(child.title,()=>selecionarConversa(child.conversation_id)));
      relations.hidden=false;
    }catch{/* Backend older than this frontend keeps normal conversation navigation. */}
  });
  new MutationObserver(()=>{for(const row of chatScroll.querySelectorAll('[data-message-index]'))row._updateMessageActions?.();}).observe(document.body,{attributes:true,attributeFilter:['class']});
})();
