/* Navigation-only commands and the existing content-search service. */
(() => {
  const el = id => document.getElementById(id), dialog = el('commandPalette'), query = el('commandQuery');
  const results = el('commandResults');
  const node = (tag, text) => { const n = document.createElement(tag); n.textContent = text; return n; };
  let items = [], selected = 0, timer = null, version = 0, sidebarVersion = 0, sidebarTimer = null;
  let favorites = [];
  try { favorites = JSON.parse(localStorage.getItem('verna.commandFavorites')) || []; } catch {}
  if (!Array.isArray(favorites)) favorites = [];
  function allCommands() {
    const commands = [
      {id:'new',label:'Nova conversa',run:()=>el('convNewBtn').click(), unavailable:document.body.classList.contains('busy')},
      {id:'activity',label:'Abrir Atividade',run:()=>vernaContext.open('activity')},
      {id:'inference',label:'Abrir Inferência',run:()=>vernaContext.open('inference')},
      {id:'files',label:'Visualizar arquivos',run:()=>vernaContext.open('file')},
      {id:'plan',label:'Acompanhar plano',run:()=>vernaContext.open('plan')},
      {id:'changes',label:'Ver alterações de arquivos',run:()=>vernaContext.open('changes')},
      {id:'browser',label:'Ver páginas do navegador',run:()=>vernaContext.open('browser')},
      {id:'projects',label:'Gerenciar projetos',run:()=>el('manageProjects').click()},
      {id:'sidebar',label:'Alternar navegação',run:()=>el('toggleSidebar').click()}
    ];
    if (el('openMessageLink')) commands.push({id:'message-link',label:'Abrir link de mensagem',run:()=>el('openMessageLink').click()});
    if (el('openUIDiagnostics')) commands.push({id:'ui-diagnostics',label:'Diagnóstico da interface',run:()=>el('openUIDiagnostics').click()});
    if (window.vernaLayouts) {
      for (const [id,label] of Object.entries(vernaLayouts.names)) commands.push({id:'layout:'+id,label:'Workspace · '+label,run:()=>vernaLayouts.apply(id)});
      commands.push({id:'layout:restore',label:'Workspace · Restaurar layout anterior',run:()=>vernaLayouts.restore()});
    }
    for (const source of document.querySelectorAll('.workspace-shortcuts button:not(.pin-tool)')) {
      commands.push({id:'tool:'+(source.id || source.dataset.workspace),label:'Ferramentas · '+source.textContent,run:()=>source.click()});
    }
    for (const c of conversasCache) commands.push({id:'chat:'+c.id,label:'Conversa · '+c.titulo,run:()=>selecionarConversa(c.id),unavailable:document.body.classList.contains('busy')});
    for (const o of el('projectFilter').options) commands.push({id:'project:'+o.value,label:'Projeto · '+o.textContent,run:()=>{el('projectFilter').value=o.value;el('projectFilter').dispatchEvent(new Event('change'));}});
    return commands;
  }
  function select(index) {
    selected = Math.max(0, Math.min(items.length - 1, index));
    [...results.querySelectorAll('[role=option]')].forEach((row,i)=>row.setAttribute('aria-selected',String(i===selected)));
    const row = el('command-'+selected);
    if (row) { query.setAttribute('aria-activedescendant', row.id); row.scrollIntoView({block:'nearest'}); }
    else query.removeAttribute('aria-activedescendant');
    const item = items[selected]; el('pinCommand').disabled = !item || item.id.startsWith('match:');
    el('pinCommand').textContent = item && favorites.includes(item.id) ? 'Desafixar selecionado' : 'Fixar selecionado';
  }
  async function run(index) {
    const item = items[index]; if (!item || item.unavailable) return;
    dialog.close();
    const diagnostic=window.vernaDiagnostics?.start('command-dispatch');
    try { await item.run(); } catch(e) { vernaWorkspace.toast(e.message || String(e), {type:'error'}); }
    finally {window.vernaDiagnostics?.end(diagnostic);}
  }
  function render(next) {
    items = next; results.replaceChildren();
    next.forEach((item,i)=>{
      const row = node('div', (favorites.includes(item.id)?'★ ':'')+item.label+(item.unavailable?' · Indisponível durante geração':''));
      row.id='command-'+i; row.setAttribute('role','option'); row.setAttribute('aria-disabled',String(!!item.unavailable));
      row.onclick=()=>run(i); results.append(row);
    });
    if (!next.length) results.append(node('p','Nenhum resultado.'));
    select(0);
  }
  async function searchPage(text, offset = 0) {
    if (text.length < 2 || !window.pywebview?.api?.workspace) return {items: [], next_offset: null};
    return await vernaWorkspace.call('conversation_search', {query:text,project_id:el('projectFilter').value,offset});
  }
  async function navigateMatch(match) {
    if (window.vernaMessages) return vernaMessages.navigate(match);
    if (document.body.classList.contains('busy')) return;
    await selecionarConversa(match.conversation_id);
    await window.vernaHistory?.reveal(match.message_index);
    const row = chatScroll.querySelectorAll('.msg')[match.message_index - (window.vernaHistory?.offset || 0)];
    if (row) { followLatest=false; row.tabIndex=-1; row.focus({preventScroll:true}); row.scrollIntoView({block:'center'}); }
  }
  function filterCommands() {
    const text = query.value.trim().toLocaleLowerCase();
    const score = c => (favorites.includes(c.id)?20:0)+(c.label.toLocaleLowerCase().startsWith(text)?8:0);
    const commands = allCommands().filter(c=>!text || text.split(/\s+/).every(t=>c.label.toLocaleLowerCase().includes(t))).sort((a,b)=>score(b)-score(a));
    render(commands.slice(0,60));
    const ticket=++version;
    clearTimeout(timer);
    if (text.length>=2) timer=setTimeout(async()=>{
      results.setAttribute('aria-busy','true');
      try {
        const page=await searchPage(text), matches=page.items;
        if(ticket!==version || !dialog.open)return;
        const found = matches.map(m=>({id:'match:'+m.message_id,label:`Conteúdo · ${m.titulo} · ${m.content.slice(0,160)}`,run:()=>navigateMatch(m),unavailable:document.body.classList.contains('busy')}));
        const showPage = (values, nextOffset) => {
          render([...commands.slice(0,40), ...values]);
          if (nextOffset != null) {
            const more = node('button', 'Carregar mais resultados'); more.type = 'button'; more.id = 'commandSearchMore';
            more.onclick = async () => {
              more.disabled = true;
              try {
                const next = await searchPage(text, nextOffset);
                if (ticket !== version || !dialog.open) return;
                const extra = next.items.map(m=>({id:'match:'+m.message_id,label:`Conteúdo · ${m.titulo} · ${m.content.slice(0,160)}`,run:()=>navigateMatch(m),unavailable:document.body.classList.contains('busy')}));
                showPage([...values, ...extra], next.next_offset);
              } catch { if (ticket === version) { more.disabled = false; more.textContent = 'Tentar carregar novamente'; } }
            };
            results.append(more);
          }
        };
        showPage(found, page.next_offset);
      } catch(e) { if(ticket===version) results.append(node('p','Busca no conteúdo indisponível.')); }
      finally { if(ticket===version) results.removeAttribute('aria-busy'); }
    },300);
  }
  function open() {
    if (document.querySelector('dialog:modal')) return;
    dialog.showModal(); query.value=''; filterCommands(); query.focus();
  }
  el('openCommands').onclick=open; el('closeCommands').onclick=()=>dialog.close();
  document.addEventListener('keydown',e=>{ if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'&&!e.isComposing){e.preventDefault(); if(dialog.open)dialog.close();else open();} });
  query.oninput=filterCommands;
  query.onkeydown=e=>{
    if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();select(selected+(e.key==='ArrowDown'?1:-1));}
    if(e.key==='Enter'){e.preventDefault();run(selected);}
  };
  dialog.addEventListener('close',()=>{version++;clearTimeout(timer);});
  el('pinCommand').onclick=()=>{
    const item=items[selected];if(!item)return;
    favorites=favorites.includes(item.id)?favorites.filter(id=>id!==item.id):[...favorites,item.id];
    try{localStorage.setItem('verna.commandFavorites',JSON.stringify(favorites));}catch{}
    filterCommands();query.focus();
  };
  function sidebarSearch() {
    clearTimeout(sidebarTimer);const ticket=++sidebarVersion,text=el('convSearch').value.trim(),project=el('projectFilter').value;
    if(text.length<2)return;
    sidebarTimer=setTimeout(async()=>{
      try {
        const page=await searchPage(text), matches=page.items;
        if(ticket!==sidebarVersion || project!==el('projectFilter').value)return;
        const title=node('p',matches.length?'No conteúdo das mensagens':'Nenhum trecho adicional encontrado.');title.className='search-content-label';convList.append(title);
        const appendPage = current => {
          for(const match of current.items){const b=node('button',`${match.titulo} · ${match.content.slice(0,140)}`);b.className='search-content-result';b.onclick=()=>navigateMatch(match).catch(e=>vernaWorkspace.toast(e.message,{type:'error'}));convList.append(b);}
          if (current.next_offset != null) {
            const more=node('button','Carregar mais resultados');more.type='button';more.id='sidebarSearchMore';
            more.onclick=async()=>{
              more.disabled=true;
              try { const next=await searchPage(text,current.next_offset); if(ticket!==sidebarVersion||project!==el('projectFilter').value)return;more.remove();appendPage(next); }
              catch { if(ticket===sidebarVersion){more.disabled=false;more.textContent='Tentar carregar novamente';} }
            };
            convList.append(more);
          }
        };
        appendPage(page);
      }catch{if(ticket===sidebarVersion)convList.append(node('p','Busca no conteúdo indisponível.'));}
    },300);
  }
  el('convSearch').addEventListener('input',sidebarSearch);
  el('projectFilter').addEventListener('change',sidebarSearch);
  window.vernaSearch={navigate:navigateMatch};
})();
