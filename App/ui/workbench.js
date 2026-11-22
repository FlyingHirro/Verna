/* One contextual host for the existing preview, activity and inference components. */
(() => {
  const el = id => document.getElementById(id);
  const host = el('resultPreview');
  el('contextActivity').append(el('executionPanel'));
  el('contextInference').append(el('inferencePanel'));
  el('executionPanel').hidden = false;
  const slots = {file: el('previewContent'), plan: el('contextPlan'), changes: el('contextChanges'), browser: el('contextBrowser'), activity: el('contextActivity'), inference: el('contextInference')};
  const labels = {file: 'Arquivo', plan: 'Plano', changes: 'Alterações', browser: 'Navegador', activity: 'Atividade', inference: 'Inferência'};
  el('contextTabs').setAttribute('role', 'tablist');
  for (const b of host.querySelectorAll('[data-context]')) {
    const key = b.dataset.context;
    b.id = `contextTab-${key}`; b.setAttribute('role', 'tab');
    b.setAttribute('aria-controls', slots[key].id);
    slots[key].setAttribute('role', 'tabpanel'); slots[key].setAttribute('aria-labelledby', b.id);
  }
  let active = 'file', owner = conversaAtivaId, lastFocus = null;
  const contexts = new Map();
  const operationDetails = document.createElement('section');
  operationDetails.id = 'operationDetails'; operationDetails.hidden = true;
  const operationBack = document.createElement('button'); operationBack.type = 'button';
  operationBack.textContent = 'Voltar à execução';
  const operationTitle = document.createElement('h3'); operationTitle.tabIndex = -1;
  const operationArgs = document.createElement('pre'), operationResult = document.createElement('pre');
  operationArgs.setAttribute('aria-label', 'Parâmetros da operação');
  operationResult.setAttribute('aria-label', 'Resultado da operação');
  const argsTitle = document.createElement('h4'), resultTitle = document.createElement('h4');
  argsTitle.textContent = 'Parâmetros'; resultTitle.textContent = 'Resultado';
  operationDetails.append(operationBack, operationTitle, argsTitle, operationArgs, resultTitle, operationResult);
  slots.activity.append(operationDetails);
  let operationSource = null, operationObserver = null;
  function syncOperation() {
    if (!operationSource) return;
    operationTitle.textContent = operationSource.querySelector('summary')?.textContent || 'Detalhes da operação';
    operationArgs.textContent = operationSource.querySelector('pre')?.textContent || 'Sem parâmetros registrados';
    operationResult.textContent = operationSource.querySelector('.execution-result')?.textContent || 'Aguardando resultado';
  }
  function clearOperation() {
    operationObserver?.disconnect(); operationObserver = null; operationSource = null;
    operationDetails.hidden = true;
    operationTitle.textContent = operationArgs.textContent = operationResult.textContent = '';
  }
  operationBack.onclick = () => {
    const source = operationSource;
    clearOperation();
    if (window.vernaInbox?.execution) window.vernaInbox.execution();
    else el('executionPanel').hidden = false;
    source?.querySelector('summary')?.focus();
  };
  window.addEventListener('verna:operation-close', clearOperation);
  function select(tab) {
    if (!Object.hasOwn(slots, tab)) tab = 'file';
    active = tab;
    picker.hidden = tab !== 'file';
    for (const [key, slot] of Object.entries(slots)) slot.hidden = key !== tab;
    el('previewTitle').textContent = labels[tab];
    for (const b of host.querySelectorAll('[data-context]')) {
      const selected = b.dataset.context === tab;
      b.setAttribute('aria-pressed', String(selected)); b.setAttribute('aria-selected', String(selected));
      b.tabIndex = selected ? 0 : -1;
    }
    el('inferencePanel').setAttribute('open', '');
  }
  function open(tab = active) {
    const diagnostic=window.vernaDiagnostics?.start('context-panel');
    lastFocus = document.activeElement;
    select(tab); host.hidden = false; document.body.classList.add('preview-open');
    el('openExecution').setAttribute('aria-expanded', String(tab === 'activity'));
    if (tab === 'inference') el('refreshInference').click();
    window.dispatchEvent(new Event('verna:layout'));
    window.dispatchEvent(new CustomEvent('verna:context-open', {detail: {tab: active}}));
    window.vernaDiagnostics?.end(diagnostic);
  }
  function close() {
    host.hidden = true; document.body.classList.remove('preview-open');
    el('openExecution').setAttribute('aria-expanded', 'false');
    if (lastFocus?.isConnected && !lastFocus.closest('[hidden]')) lastFocus.focus();
    window.dispatchEvent(new Event('verna:layout'));
  }
  host.querySelectorAll('[data-context]').forEach(b => b.onclick = () => open(b.dataset.context));
  el('contextTabs').addEventListener('keydown', e => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return;
    const buttons = [...el('contextTabs').querySelectorAll('[data-context]')];
    const index = buttons.indexOf(document.activeElement);
    if (index < 0) return;
    e.preventDefault();
    const next = e.key === 'Home' ? 0 : e.key === 'End' ? buttons.length - 1 : (index + (e.key === 'ArrowRight' ? 1 : -1) + buttons.length) % buttons.length;
    open(buttons[next].dataset.context); buttons[next].focus(); buttons[next].scrollIntoView({block: 'nearest', inline: 'nearest'});
  });
  el('openExecution').onclick = () => !host.hidden && active === 'activity' ? close() : open('activity');
  el('openInference').onclick = () => open('inference');
  el('closeInference').onclick = close;
  el('closePreview').onclick = close;
  // Remove the legacy close listener by making closing the shared host idempotent.
  el('closePreview').addEventListener('click', close);
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && !host.hidden && !document.querySelector('dialog:modal')) { close(); }
  });
  const picker = document.createElement('button'); picker.type = 'button'; picker.textContent = 'Escolher arquivo';
  picker.id = 'chooseContextFile';
  picker.onclick = async () => {
    picker.disabled = true;
    try { const files = await vernaWorkspace.call('artifact_choose'); if (files.length) await vernaWorkspace.preview(files[0]); }
    catch (e) { vernaWorkspace.toast(e.message, {type: 'error'}); }
    finally { picker.disabled = false; }
  };
  host.querySelector('header').insertBefore(picker, el('closePreview'));
  slots.file.append(Object.assign(document.createElement('p'), {textContent: 'Escolha um arquivo ou abra um resultado da conversa.'}));
  function storeContext() {
    const fragment = document.createDocumentFragment();
    while (slots.file.firstChild) fragment.append(slots.file.firstChild);
    contexts.set(owner, {tab: active, open: !host.hidden, file: fragment});
    if (contexts.size > 30) contexts.delete(contexts.keys().next().value);
  }
  window.addEventListener('verna:conversation', event => {
    if (owner === event.detail.id) return;
    const hadOperation = !operationDetails.hidden;
    clearOperation();
    if (hadOperation) {
      if (window.vernaInbox?.execution) window.vernaInbox.execution();
      else el('executionPanel').hidden = false;
    }
    storeContext(); owner = event.detail.id;
    const saved = contexts.get(owner);
    slots.file.replaceChildren();
    if (saved) { slots.file.append(saved.file); select(saved.tab); if (saved.open) open(saved.tab); else close(); }
    else { slots.file.append(Object.assign(document.createElement('p'), {textContent:'Escolha um arquivo ou abra um resultado da conversa.'})); select('file'); close(); }
  });
  let width = 420;
  try { width = Number(localStorage.getItem('verna.contextWidth')) || width; } catch {}
  function setWidth(value) {
    width = Math.max(320, Math.min(680, value));
    document.documentElement.style.setProperty('--context-width', `${width}px`);
    el('contextResize').setAttribute('aria-valuenow', String(width));
  }
  setWidth(width);
  function saveWidth() { try { localStorage.setItem('verna.contextWidth', String(width)); } catch {} }
  const handle = el('contextResize');
  handle.onpointerdown = e => { handle.setPointerCapture(e.pointerId); };
  handle.onpointermove = e => { if (handle.hasPointerCapture(e.pointerId)) setWidth(innerWidth - e.clientX); };
  handle.onpointerup = e => { handle.releasePointerCapture(e.pointerId); saveWidth(); };
  handle.onkeydown = e => { if (['ArrowLeft', 'ArrowRight'].includes(e.key)) { e.preventDefault(); setWidth(width + (e.key === 'ArrowLeft' ? 24 : -24)); saveWidth(); } };
  window.vernaContext = {open, close, select,
    resize(value) { setWidth(value); saveWidth(); },
    operation(card) {
      clearOperation();
      operationSource = card;
      syncOperation();
      operationObserver = new MutationObserver(syncOperation);
      operationObserver.observe(card, {subtree: true, childList: true, characterData: true});
      open('activity');
      window.dispatchEvent(new Event('verna:activity-operation'));
      el('executionPanel').hidden = true;
      operationDetails.hidden = false;
      operationTitle.focus();
      operationDetails.scrollIntoView({block: 'start'});
    }, get active() { return active; }};
})();
