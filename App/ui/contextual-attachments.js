/* One attachment list and the existing file viewer, including saved references. */
(() => {
  const normalized=path=>String(path).replaceAll('\\','/').toLocaleLowerCase();
  function add(meta,clientKey=null){
    if(anexosSelecionados.some(a=>normalized(a.path)===normalized(meta.path)))return;
    anexosSelecionados.push({...meta,nome:meta.name,clientKey});renderizarAnexos();
  }
  async function addPaths(paths){
    const cid=conversaAtivaId;
    const pending=paths.filter(p=>!anexosSelecionados.some(a=>normalized(a.path)===normalized(p)));
    if(!pending.length)return;
    const items=await vernaWorkspace.call('attachments_describe',{paths:pending});
    if(cid!==conversaAtivaId)return;
    for(const meta of items)add(meta);
  }
  async function preview(file){
    try{
      let meta=file;
      if(!meta.artifact_id){const items=await vernaWorkspace.call('attachments_describe',{paths:[file.path]});meta=items[0];}
      await vernaWorkspace.preview({id:meta.artifact_id,name:file.nome||file.name||meta.name,path:meta.path});
    }catch(e){vernaWorkspace.toast(e.message,{type:'error'});}
  }
  const descriptions=new Map();
  async function describe(file,cid){
    if(file.kind)return file;
    const key=`${cid}:${normalized(file.path)}`;
    if(!descriptions.has(key)){
      const pending=vernaWorkspace.call('attachments_describe',{paths:[file.path],conversation_id:Number(cid)})
        .then(items=>items[0]).catch(error=>{descriptions.delete(key);throw error;});
      descriptions.set(key,pending);
      if(descriptions.size>32)descriptions.delete(descriptions.keys().next().value);
    }
    return descriptions.get(key);
  }
  function renderFile(card,file){
    card.replaceChildren();
    const name=file.nome||file.name||String(file.path).split(/[\\/]/).pop();
    const label=document.createElement('button');label.type='button';
    label.className='message-file-label';label.textContent=name;
    label.onclick=()=>preview(file);
    if(file.kind==='image'&&file.thumbnail){
      card.className='message-file message-file-image';
      const open=document.createElement('button');open.type='button';open.className='message-image-open';
      open.setAttribute('aria-label',`Ampliar ${name}`);open.onclick=()=>preview(file);
      const image=document.createElement('img');image.src=file.thumbnail;image.alt=name;
      image.loading='lazy';image.decoding='async';
      image.onerror=()=>{open.remove();card.classList.add('preview-unavailable');};
      open.append(image);card.append(open,label);
    }else if(file.kind==='text'&&file.text_preview!=null){
      card.className='message-file message-file-text';
      const heading=document.createElement('span');heading.className='message-file-type';heading.textContent='Texto';
      const text=document.createElement('pre');text.textContent=file.text_preview;
      card.append(heading,label,text);
    }else{
      card.className='message-file message-file-document';
      const type=document.createElement('span');type.className='message-file-type';
      type.textContent=file.kind==='image'?'Imagem · prévia indisponível':file.extension?.replace('.','').toUpperCase()||'Arquivo';
      card.append(type,label);
    }
  }
  const waiting=new Set();
  const observer=new IntersectionObserver(entries=>{
    for(const entry of entries){
      if(!entry.isIntersecting)continue;
      observer.unobserve(entry.target);
      waiting.delete(entry.target);
      entry.target._loadPreview?.();
    }
  },{root:chatScroll,rootMargin:'200px'});
  window.addEventListener('verna:conversation',()=>{
    for(const card of waiting)if(!card.isConnected){observer.unobserve(card);waiting.delete(card);}
  });
  function references(row,files){
    const previous=row.querySelector('.message-files');
    const signature=JSON.stringify((files||[]).map(f=>f.path));
    if(previous?.dataset.files===signature)return;
    if(previous){previous.querySelectorAll('.message-file').forEach(c=>{observer.unobserve(c);waiting.delete(c);});previous.remove();}
    if(!files?.length)return;
    const group=document.createElement('div');group.className='message-files';group.dataset.files=signature;
    for(const file of files){
      const card=document.createElement('div');renderFile(card,file);group.append(card);
      if(!file.kind){
        card._loadPreview=async()=>{
          try{const meta=await describe(file,row.dataset.conversationId);if(card.isConnected&&meta)renderFile(card,{...meta,name:file.name||meta.name});}
          catch{if(card.isConnected)card.title='Prévia indisponível. Clique no nome para tentar abrir.';}
        };
        waiting.add(card);observer.observe(card);
      }
    }
    row.querySelector('.message-content')?.append(group);
  }
  window.addEventListener('verna:message',event=>references(event.detail.row,event.detail.metadata?.attachments));
  window.vernaFiles={add,addPaths,preview,references};
})();
