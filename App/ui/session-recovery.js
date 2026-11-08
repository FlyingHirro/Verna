/* Drafts and reading metadata use the bridge; layout persistence stays in layouts.js. */
(() => {
  let owner = null, timer = null, blockedNotice = false, failureNotice=false, chain = Promise.resolve();
  const drafts=new Map();
  function snapshot() {
    const bounds=chatScroll.getBoundingClientRect();
    const anchor=[...chatScroll.querySelectorAll('[data-message-id]')].find(row=>row.getBoundingClientRect().bottom>bounds.top);
    return {conversation_id:owner,draft:input.value,position:{top:chatScroll.scrollTop,shown:chatScroll.querySelectorAll('[data-message-index]').length,follow:followLatest,
      anchor_id:anchor?Number(anchor.dataset.messageId):null,anchor_offset:anchor?anchor.getBoundingClientRect().top-bounds.top:0}};
  }
  function flush() {
    clearTimeout(timer);
    if (!owner || !window.pywebview?.api?.workspace) return chain;
    const data=snapshot();
    drafts.set(owner,data);if(drafts.size>30)drafts.delete(drafts.keys().next().value);
    chain=chain.catch(()=>{}).then(async()=>{
      const result=await vernaWorkspace.call('session_save',data);
      if(result?.draft_blocked&&!blockedNotice&&owner===data.conversation_id){blockedNotice=true;vernaWorkspace.toast('Este rascunho não foi salvo para recuperação: contém possível credencial ou excede o limite.',{type:'warning'});}
    }).catch(()=>{if(!failureNotice){failureNotice=true;vernaWorkspace.toast('Não foi possível atualizar a recuperação da sessão. O rascunho continua disponível nesta janela.',{type:'warning',persistent:true});}});
    return chain;
  }
  const schedule=()=>{clearTimeout(timer);timer=setTimeout(flush,350);};
  window.addEventListener('verna:conversation',event=>{
    if(owner===event.detail.id)return;
    owner=event.detail.id;blockedNotice=false;
    input.value=drafts.get(owner)?.draft??event.detail.session?.draft??'';input.dispatchEvent(new Event('input'));
    schedule();
  });
  input.addEventListener('input',schedule);input.addEventListener('blur',flush);
  chatScroll.addEventListener('scroll',schedule,{passive:true});
  composer.addEventListener('submit',()=>setTimeout(flush,0));
  document.addEventListener('visibilitychange',()=>{if(document.hidden)flush();});
  window.vernaSession={flush,recovered(info){
    if(!info)return;
    if(info.restored)vernaWorkspace.toast('Sessão recuperada. Conversa, layout e rascunho disponível restaurados.');
    if(info.operations?.length||info.unconfirmed_actions){
      const recoverable=(info.operations||[]).filter(o=>o.recoverable).length;
      const unavailable=(info.operations||[]).length-recoverable;
      vernaWorkspace.toast(`${recoverable} tarefa(s) com contexto para retomada manual; ${unavailable} sem contexto recuperável; ${info.unconfirmed_actions||0} chamada(s) sem resultado confirmado. Nada foi repetido. Consulte Tarefas e Ações.`,{type:'warning',persistent:true});
    }
  }};
})();
