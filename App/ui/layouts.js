/* Optional presentation presets: never touch conversation, tools or inference state. */
(() => {
  const el = id => document.getElementById(id);
  const names = {custom:'Personalizado',focus:'Focus',development:'Development',research:'Research',diagnostics:'Diagnostics'};
  let name='custom', previous=null, applying=false, initialized=false, remembered=null;
  try { remembered=JSON.parse(localStorage.getItem('verna.workspaceLayout')); } catch {}
  function snapshot() {
    return {name,sidebar:document.body.classList.contains('sidebar-collapsed'),
      open:!el('resultPreview').hidden,tab:vernaContext.active,width:Number(el('contextResize').getAttribute('aria-valuenow'))};
  }
  function save() {
    if (applying) return;
    const layout=snapshot();
    try { localStorage.setItem('verna.workspaceLayout',JSON.stringify({...layout,previous})); } catch {}
  }
  function present(layout) {
    applying=true;
    name=Object.hasOwn(names,layout.name)?layout.name:'custom';
    el('workspacePreset').value=name;
    document.body.dataset.workspace=name;
    const collapsed=document.body.classList.contains('sidebar-collapsed');
    if (collapsed!==!!layout.sidebar) el('toggleSidebar').click();
    if (Number.isFinite(layout.width)) vernaContext.resize(layout.width);
    const tab=['file','plan','changes','browser','activity','inference'].includes(layout.tab)?layout.tab:'file';
    if(layout.open)vernaContext.open(tab);else vernaContext.close();
    applying=false;save();
  }
  function apply(next) {
    if (!Object.hasOwn(names,next)) return;
    previous=snapshot();
    const layout={...previous,name:next};
    if(next==='focus')Object.assign(layout,{sidebar:true,open:false});
    if(next==='development'||next==='research')Object.assign(layout,{sidebar:false,open:true,tab:'file'});
    if(next==='diagnostics')Object.assign(layout,{sidebar:true,open:true,tab:'activity'});
    present(layout);
  }
  function restore() {
    if(!previous)return;
    const target=previous; previous=snapshot(); present(target);
  }
  el('workspacePreset').onchange=()=>apply(el('workspacePreset').value);
  el('restoreLayout').onclick=restore;
  el('resetLayout').onclick=()=>{previous=snapshot();present({name:'custom',sidebar:false,open:false,tab:'file',width:420});};
  window.addEventListener('verna:layout',save);
  window.addEventListener('beforeunload',save);
  window.addEventListener('verna:conversation',()=>{
    if(initialized)return;initialized=true;
    if(remembered&&typeof remembered==='object'){previous=remembered.previous||null;present(remembered);}
  });
  window.vernaLayouts={apply,restore,names};
})();
