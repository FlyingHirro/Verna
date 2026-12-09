/* Packaged UI: no remote scripts, HTML from the PC, cookies or web storage. */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const waiting = new Map();
  let serial = 0, connected = false, paired = false, paused = false, polling = false, generation = 0;
  let state = null, cid = null, cursor = 0, instance = '', endpoint = '', autonomous = false;
  let activeRequest = null, pendingSend = null, approval = null, pageOffset = 0;
  let stream = '', kept = 0, thought = '', historyVersion = 0, page = 'pair';
  const drafts = new Map();
  const attachments = new Map(), options = new Map(), pending = new Map();
  const workspace = window.mobileWorkspace;
  let rich = false, catalog = null, restored = null, saving = Promise.resolve(), saveTimer;
  let sharing = {}, recording = null, transcribing = false, playback = null, searchVersion = 0, searchTimer, starting = false;
  let stateTicket = 0;
  let noticeTimer;

  window.nativeResult = (id, data, error) => {
    const call = waiting.get(id);
    if (!call) return;
    waiting.delete(id); clearTimeout(call.timer);
    if (error) call.reject(Object.assign(new Error(error), {status: data?.status}));
    else call.resolve(data);
  };
  function native(method, ...args) {
    return new Promise((resolve, reject) => {
      if (!window.VernaNative) return reject(new Error('Abra este app instalado no Android para conectar ao PC.'));
      const id = String(++serial);
      const timer = setTimeout(() => { waiting.delete(id); reject(new Error('Conexão demorou demais. Confira o computador.')); }, ['pick', 'saveFile', 'microphone'].includes(method) ? 240000 : 35000);
      waiting.set(id, {resolve, reject, timer});
      try { window.VernaNative[method](id, ...args); }
      catch (error) { waiting.delete(id); clearTimeout(timer); reject(error); }
    });
  }
  const request = (path, data) => native('request', data === undefined ? 'GET' : 'POST', path, JSON.stringify(data || {}));
  function notice(text) {
    const alert = $('notice'), dialog = topSheet();
    (dialog || document.body).append(alert);
    alert.textContent = text; alert.hidden = false;
    if (dialog) alert.scrollIntoView({block: 'nearest'});
    clearTimeout(noticeTimer); noticeTimer = setTimeout(() => { alert.hidden = true; }, 8000);
  }
  const topSheet = () => $('approvalSheet').open ? $('approvalSheet') : [...document.querySelectorAll('dialog[open]')].pop();
  function showActions(title, ...actions) {
    $('actionTitle').textContent = title;
    $('actionList').replaceChildren(...actions);
    $('actionSheet').showModal();
  }
  function connection(ok, text) {
    connected = ok;
    const status = text || (ok ? 'Conectada ao computador' : 'Computador desconectado');
    $('connectionDot').className = ok ? 'online' : 'offline';
    if ($('connectionText').textContent !== status) $('connectionText').textContent = status;
    $('brand').title = status;
    syncSend();
    syncRecording();
  }
  function showPage(name) {
    if (page === 'chat' && name !== 'chat') stopPlayback();
    page = name;
    for (const destination of ['chat', 'workspace', 'computer']) {
      const current = destination === name;
      $(destination + 'View').hidden = !current;
      const tab = $(destination + 'Tab');
      tab.classList.toggle('selected', current);
      if (current) tab.setAttribute('aria-current', 'page');
      else tab.removeAttribute('aria-current');
    }
    $('pairView').hidden = name !== 'pair';
    $('bottomNav').hidden = $('brand').hidden = name === 'pair';
    $('historyButton').hidden = $('newButton').hidden = name !== 'chat';
    if (name === 'workspace' && rich) workspace.render();
    if (name === 'computer') loadComputer();
    if (name === 'chat') requestAnimationFrame(() => { resizePrompt(); syncLatest(); });
    syncTitle();
  }
  function nearBottom() { const el = $('messages'); return el.scrollHeight - el.scrollTop - el.clientHeight < 140; }
  function syncLatest() { $('latestButton').hidden = page !== 'chat' || !cid || nearBottom(); }
  let scrollFrame = 0;
  function scrollEnd() {
    // Many stream deltas can arrive per frame; scroll once.
    if (scrollFrame) return;
    scrollFrame = requestAnimationFrame(() => { scrollFrame = 0; $('messages').scrollTop = $('messages').scrollHeight; syncLatest(); });
  }
  // Re-rendering Markdown on every delta is quadratic in the reply length.
  // Draw the first delta at once, then at most every STREAM_INTERVAL ms.
  // Battery saver stretches it to about 3 redraws a second.
  let streamInterval = 90, streamDrawn = 0, streamTimer = 0;
  window.mobilePowerSave = saving => {
    streamInterval = saving ? 320 : 90;
    document.documentElement.classList.toggle('power-save', !!saving);
  };
  function drawStream(force = false) {
    const wait = streamInterval - (performance.now() - streamDrawn);
    if (!force && wait > 0) {
      if (!streamTimer) streamTimer = setTimeout(() => { streamTimer = 0; drawStream(true); }, wait);
      return;
    }
    clearTimeout(streamTimer); streamTimer = 0;
    streamDrawn = performance.now();
    const follow = nearBottom();
    renderText($('streamText'), stream);
    $('streamMessage').hidden = !stream && !thought;
    if (follow) scrollEnd(); else syncLatest();
  }
  $('messages').addEventListener('scroll', syncLatest, {passive: true});
  $('latestButton').onclick = () => { scrollEnd(); $('messages').focus({preventScroll: true}); };
  function renderText(target, text) {
    if (roleMarkup(target, text)) return;
    // The fallback also keeps model output inert.
    target.replaceChildren();
    String(text).split(/(```[\s\S]*?```)/g).forEach(part => {
      if (part.startsWith('```') && part.endsWith('```')) {
        const code = document.createElement('pre');
        code.textContent = part.slice(3, -3).replace(/^[\w+-]*\n/, ''); target.append(code);
      } else target.append(document.createTextNode(part));
    });
  }
  function iconPath(path) {
    const namespace = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(namespace, 'svg'), shape = document.createElementNS(namespace, 'path');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    shape.setAttribute('d', path);
    svg.append(shape);
    return svg;
  }
  function iconAction(label, path, callback) {
    const button = workspace.button('', callback, 'icon-button');
    button.setAttribute('aria-label', label);
    button.append(iconPath(path));
    return button;
  }
  const moreIcon = 'M5 12h.6M12 12h.6M19 12h.6';
  const copyIcon = 'M8 16H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v3m-6 0h9a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-9a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2z';
  const soundIcon = 'M3 9v6h4l5 4V5L7 9H3Zm13 0a4 4 0 0 1 0 6m3-9a8 8 0 0 1 0 12';
  const stopIcon = 'M6 6h12v12H6z';
  function syncPlayback(root = $('messageList')) {
    for (const button of root.querySelectorAll('[data-speech-key]')) {
      const speaking = button.dataset.speechKey === playback?.key;
      button.setAttribute('aria-label', speaking ? 'Parar voz' : 'Ouvir');
      button.setAttribute('aria-pressed', String(speaking));
      button.replaceChildren(iconPath(speaking ? stopIcon : soundIcon));
    }
  }
  function stopPlayback() {
    if (!playback) return;
    playback = null;
    syncPlayback();
    return native('speak', '', '').catch(error => notice(error.message));
  }
  window.mobileSpeechEnded = (token, error) => {
    if (playback?.token !== token) return;
    playback = null;
    syncPlayback();
    if (error) notice(error);
  };
  function bubble(role, text) {
    const node = document.createElement('article'); node.className = `message ${role === 'user' ? 'user' : 'assistant'}`;
    const label = document.createElement('p'); label.className = 'message-label' + (role === 'user' ? ' sr-only' : ''); label.textContent = role === 'user' ? 'Você' : 'Verna';
    const content = document.createElement('div'); content.className = 'message-content'; renderText(content, text);
    node.append(label, content);
    return node;
  }
  function setActivity(text) {
    const activity = $('activity');
    if (activity.textContent !== text) activity.textContent = text;
    activity.hidden = false;
  }
  function syncTitle() {
    const title = page === 'chat' && cid && $('messageList').children.length
      ? state?.conversations?.find(item => item.id === cid)?.titulo || '' : '';
    if ($('chatTitle').textContent !== title) $('chatTitle').textContent = title;
    $('chatTitle').hidden = !title;
  }
  function greet() {
    const hour = new Date().getHours();
    $('greeting').textContent = hour < 5 ? 'Boa noite,' : hour < 12 ? 'Bom dia,' : hour < 18 ? 'Boa tarde,' : 'Boa noite,';
  }
  function running() {
    const tasks = (state?.tasks || []).some(t => t.conversation_id === cid && ['queued', 'running', 'waiting', 'resuming'].includes(t.status));
    return !!activeRequest || tasks;
  }
  function syncSend() {
    const hasDraft = $('prompt').value.trim() || (rich && attachments.get(cid)?.length);
    $('sendButton').disabled = !connected || !hasDraft || starting;
  }
  function syncComposer() {
    const busy = running();
    $('sendButton').hidden = busy; $('stopButton').hidden = !busy;
    $('prompt').disabled = false;
    $('welcome').hidden = $('messageList').children.length > 0 || busy;
    if (!$('welcome').hidden) greet();
    syncTitle();
    $('streamMessage').hidden = !busy || (!stream && !thought);
    if (!busy) $('activity').hidden = true;
    syncSend();
    syncLatest();
  }
  async function loadHistory(older = false, follow = true) {
    if (!cid) return;
    const target = cid, version = ++historyVersion;
    const step = rich ? 40 : 80;
    const offset = typeof older === 'number' ? older : older ? Math.max(0, pageOffset - step) : undefined;
    const data = rich ? await request('/v2/history', {conversation_id: target, offset})
      : await request(`/v1/history?conversation_id=${target}${older ? `&offset=${offset}` : ''}`);
    if (target !== cid || version !== historyVersion) return;
    // Reuse rendered messages that did not change: a finished turn reloads the
    // page, and parsing, sanitizing and highlighting every message again is slow.
    const previous = new Map();
    if (older !== true) for (const item of $('messageList').children) if (rendered.has(item)) previous.set(item.dataset.id, item);
    const nodes = data.items.map(m => {
      const key = messageKey(m, target), reuse = previous.get(String(m.id));
      if (reuse && rendered.get(reuse) === key) return reuse;
      const node = bubble(m.role, m.content);
      rendered.set(node, key);
      if (rich) addMessageTools(node, m, target);
      else if (m.attachments?.length) { const info = document.createElement('p'); info.className = 'subtle'; info.textContent = 'Anexos no PC: ' + m.attachments.map(a => a.name).join(', '); node.append(info); }
      node.dataset.id = String(m.id); return node;
    });
    if (older === true) {
      const previousHeight = $('messages').scrollHeight;
      const existing = new Set([...$('messageList').children].map(n => n.dataset.id));
      $('messageList').prepend(...nodes.filter(n => !existing.has(n.dataset.id)));
      $('messages').scrollTop += $('messages').scrollHeight - previousHeight;
    } else if (nodes.length !== $('messageList').children.length || nodes.some((n, i) => n !== $('messageList').children[i])) {
      $('messageList').replaceChildren(...nodes);
    }
    pageOffset = data.offset; $('olderButton').hidden = !data.has_more;
    syncComposer(); if (offset === undefined && follow) scrollEnd();
  }
  const rendered = new WeakMap();
  const messageKey = (m, conversation) => JSON.stringify([conversation, rich, m.role, m.content, m.attachments || null]);
  function restoreLive() {
    const runningRequest = (state?.requests || []).find(r => r.conversation_id === cid && r.status === 'running');
    activeRequest = runningRequest?.request_id || null;
    const live = state?.live?.[String(cid)];
    const keptText = live?.kept || ''; stream = keptText + (live?.text || ''); kept = keptText.length; thought = live?.thought || '';
    renderText($('streamText'), stream); $('thoughtText').textContent = thought; $('thoughtBlock').hidden = !thought;
    if (running()) setActivity(stream ? 'Verna está respondendo…' : 'Trabalhando no computador…');
    syncComposer();
  }
  async function selectChat(id) {
    if (id !== cid) stopPlayback();
    if (cid !== null) captureDraft();
    cid = id; restoreDraft(); scheduleSave();
    stream = thought = ''; kept = 0; $('messageList').replaceChildren();
    restoreLive(); showPage('chat');
    await loadHistory();
    if (rich) await recoverRequest().catch(error => notice(error.message));
  }
  async function applyState(data, initial = false) {
    if (state && data.instance === instance && data.cursor < cursor) return;
    state = data; cursor = data.cursor; instance = data.instance;
    const wasRich = rich;
    rich = data.capabilities?.chat === 2;
    syncCapabilities();
    $('monitorButton').hidden = !rich;
    $('compatibility').hidden = rich;
    $('legacyTasks').hidden = $('tasksList').hidden = rich;
    if (rich && (!wasRich || !catalog)) loadCatalog().catch(() => {});
    connection(true); paired = true;
    if (cid === null || (!rich && !data.conversations.some(c => c.id === cid))) {
      cid = data.conversations[0]?.id || null;
      if (!cid) cid = (await request('/v1/conversations', {})).id;
      restoreDraft();
    }
    if (rich) renderAttachments();
    restoreLive(); renderTasks();
    if (initial) {
      if (page === 'pair') showPage('chat');
      try { await loadHistory(); }
      catch (error) {
        if (!rich || !error.message.includes('Conversa não encontrada')) throw error;
        cid = data.conversations[0]?.id || (await request('/v1/conversations', {})).id;
        restoreDraft();
        await loadHistory();
      }
      if (rich) await recoverRequest().catch(error => notice(error.message));
      if (rich) restoreAttachmentPreviews();
    }
    reconcileApproval(data.pending || {});
  }
  async function refreshState(history = false, follow = true) {
    const current = generation;
    const ticket = ++stateTicket;
    const data = await request('/v1/state');
    if (current !== generation || !paired || ticket !== stateTicket) return;
    await applyState(data);
    if (history) await loadHistory(false, follow);
  }
  async function reconnect() {
    const current = generation;
    const button = $('reconnectButton'); button.disabled = true;
    try { const data = await request('/v1/state'); if (current !== generation || !paired) return; await applyState(data, true); startPolling(); }
    catch (error) { connection(false); notice(error.message); }
    finally { button.disabled = false; }
  }
  async function processEvents(data) {
    if (data.instance !== instance || data.reset) { await refreshState(true); return; }
    let needsState = false, needsHistory = false;
    const changedTasks = new Set();
    for (const event of data.events) {
      if (event.seq <= cursor) continue;
      const value = event.data;
      if (event.kind === 'text' && value.conversation_id === cid) {
        // keep: text shown before tool calls stays; reset clears only what came after it.
        if (value.kind === 'reset') stream = stream.slice(0, kept);
        if (value.kind === 'keep' && stream.length > kept) { stream += '\n\n'; kept = stream.length; }
        if (value.kind === 'delta') stream += value.text;
        drawStream(value.kind === 'reset');
        setActivity('Verna está respondendo…');
      } else if (event.kind === 'thought' && value.conversation_id === cid) {
        const follow = nearBottom();
        thought += value.text; $('thoughtText').textContent = thought; $('thoughtBlock').hidden = !thought;
        $('streamMessage').hidden = !stream && !thought;
        if (follow) scrollEnd();
      } else if (event.kind === 'tool' && value.conversation_id === cid) {
        setActivity((value.done ? 'Retornou: ' : 'Executando: ') + value.name);
      } else if (event.kind === 'finished') {
        needsState = true;
        if (rich && pending.get(value.conversation_id)?.request_id === value.request_id) clearSent(value.conversation_id);
        if (value.conversation_id === cid) { activeRequest = null; stream = thought = ''; kept = 0; clearTimeout(streamTimer); streamTimer = 0; needsHistory = true; }
      } else if (event.kind === 'task') {
        changedTasks.add(value.task_id);
        needsState = true;
        if (value.conversation_id === cid && !['queued', 'running', 'waiting', 'resuming'].includes(value.status)) needsHistory = true;
      } else if (event.kind === 'confirm' || event.kind === 'menu') {
        showApproval(event.kind, value);
      } else if (event.kind.endsWith('_closed')) {
        if (approval && approval.data.id === value) { $('approvalSheet').close(); approval = null; }
      }
    }
    cursor = Math.max(cursor, data.cursor);
    if (rich && changedTasks.size) workspace.changed(changedTasks, page === 'workspace');
    if (needsState) await refreshState(needsHistory || !running(), nearBottom());
  }
  let wakeRetry = null;
  function retryPause(delay) {
    return new Promise(resolve => {
      const timer = Number.isFinite(delay) ? setTimeout(done, delay) : 0;
      function done() { clearTimeout(timer); if (wakeRetry === done) wakeRetry = null; resolve(); }
      wakeRetry = done;
    });
  }
  window.addEventListener('online', () => wakeRetry?.());
  function startPolling() {
    if (polling || !paired || paused) return;
    polling = true;
    const current = generation;
    (async () => {
      let failures = 0;
      while (paired && !paused && current === generation) {
        try {
          const data = await request(`/v1/events?after=${cursor}${rich ? '&limit=40' : ''}`);
          if (current !== generation || paused) break;
          if (!connected) await refreshState(true);
          await processEvents(data); connection(true); failures = 0;
        } catch (error) {
          if (current !== generation || paused) break;
          // Offline, wait for the network (checking each minute) instead of retrying; otherwise back off
          // (1.5, 3, 6, 12, 20 s). Coming back online retries at once.
          const offline = navigator.onLine === false;
          connection(false, offline ? 'Sem rede no celular' : 'Reconectando ao computador…');
          if (failures++ === 0 && !offline) notice(error.message);
          await retryPause(offline ? 60000 : Math.min(20000, 1500 * 2 ** (failures - 1)));
        }
      }
      polling = false;
      if (paired && !paused && current !== generation) startPolling();
    })();
  }
  async function newChat() {
    if (!connected) return notice('Conecte ao computador para criar uma conversa.');
    try {
      const result = await request('/v1/conversations', {}); await refreshState();
      $('historySheet').close(); await selectChat(result.id);
    } catch (error) { notice(error.message); }
  }
  function renderConversations() {
    const search = $('historySearch').value.toLocaleLowerCase();
    $('conversationsList').replaceChildren(...(state?.conversations || []).filter(c => c.titulo.toLocaleLowerCase().includes(search)).map(c => {
      const button = document.createElement('button'); button.className = 'conversation-item' + (c.id === cid ? ' active' : '');
      const title = document.createElement('strong'); title.textContent = c.titulo;
      const preview = document.createElement('span'); preview.textContent = c.preview || 'Uma ideia para começar';
      button.append(title, preview); button.onclick = async () => { $('historySheet').close(); try { await selectChat(c.id); } catch (e) { notice(e.message); } }; return button;
    }));
  }
  const statuses = {queued:'Na fila',running:'Em execução',waiting:'Aguardando você',completed:'Concluída',cancelled:'Interrompida',error:'Erro',incomplete:'Incompleta',resuming:'Retomando',resumed:'Retomada',interrupted:'Interrompida'};
  function renderTasks() {
    const tasks = state?.tasks || []; $('taskCount').textContent = String(tasks.length);
    $('tasksList').replaceChildren(...tasks.map(task => {
      const node = document.createElement('button'); node.className = 'task wide';
      const title = document.createElement('p'); title.className = 'task-title'; title.textContent = task.objective;
      const status = document.createElement('span'); status.className = 'task-status ' + task.status; status.textContent = (statuses[task.status] || task.status) + ' · Abrir conversa';
      node.append(title, status); node.onclick = () => selectChat(task.conversation_id).catch(e => notice(e.message)); return node;
    }));
    if (!tasks.length) { const p = document.createElement('p'); p.className = 'subtle'; p.textContent = 'Nenhuma tarefa por enquanto.'; $('tasksList').append(p); }
  }
  async function loadComputer() {
    if (!connected) { $('modelsList').textContent = 'Reconecte ao computador para consultar os modelos.'; return; }
    try {
      const data = await request(rich ? '/v2/computer' : '/v1/computer');
      const models = (rich ? data.models : data.models?.models) || [], selected = models.find(m => m.selected);
      if (rich) {
        renderHealth(data);
        await loadCatalog().catch(() => {});
      } else await refreshState();
      const name = document.createElement('p'); name.className = 'model-name'; name.textContent = selected?.name || 'Nenhum modelo selecionado';
      const hint = document.createElement('p'); hint.className = 'subtle'; hint.textContent = models.length + (models.length === 1 ? ' modelo' : ' modelos') + ' na biblioteca do PC · llama.cpp';
      const select = document.createElement('select'); select.className = 'model-select'; select.setAttribute('aria-label', 'Modelo no computador');
      for (const model of models) { const option = new Option(model.name, model.path, model.selected, model.selected); select.add(option); }
      const apply = document.createElement('button'); apply.className = 'primary model-apply'; apply.textContent = 'Carregar no PC'; apply.disabled = !models.length;
      apply.onclick = async () => {
        apply.disabled = true; apply.textContent = 'Carregando no computador…';
        try { await request('/v1/model', {path:select.value}); notice(rich ? 'Seleção de modelo atualizada.' : 'Modelo carregado no computador.'); await loadComputer(); }
        catch (error) { notice(error.message); apply.disabled = false; apply.textContent = 'Carregar no PC'; }
      };
      select.hidden = !models.length;
      $('modelsList').replaceChildren(name, hint, select, apply);
      if (rich) $('modelsList').append(workspace.button('Descarregar', async () => {
        await request('/v2/model-unload', {}); await loadComputer();
      }));
    } catch (error) { $('modelsList').textContent = error.message; }
  }
  function showApproval(kind, data) {
    if (approval?.data.id === data.id && approval.kind === kind) return;
    approval = {kind, data};
    $('approvalTitle').textContent = kind === 'confirm' ? 'Permitir esta ação?' : 'Verna precisa de você';
    $('approvalQuestion').textContent = kind === 'confirm' ? 'A Verna pediu autorização para executar: ' + data.nome : data.question;
    if (rich && data.conversation_id) {
      const owner = state?.conversations.find(item => item.id === data.conversation_id)?.titulo || 'Conversa #' + data.conversation_id;
      $('approvalQuestion').textContent = owner + ' · ' + $('approvalQuestion').textContent;
    }
    $('approvalDetail').textContent = kind === 'confirm' ? JSON.stringify(data.args, null, 2) : '';
    $('approvalDetail').hidden = kind !== 'confirm'; $('approvalYes').hidden = kind !== 'confirm';
    $('customAnswerForm').hidden = kind !== 'menu' || !data.allow_custom;
    $('customAnswer').value = '';
    $('approvalOptions').replaceChildren(...(data.options || []).map(option => {
      const button = document.createElement('button'); button.className = 'answer-option'; button.textContent = option; button.onclick = () => answerApproval(option); return button;
    }));
    if (!$('approvalSheet').open) $('approvalSheet').showModal();
  }
  function reconcileApproval(pending) {
    if (pending.confirm) showApproval('confirm', pending.confirm);
    else if (pending.menu) showApproval('menu', pending.menu);
    else if (approval) { $('approvalSheet').close(); approval = null; }
  }
  async function answerApproval(value) {
    if (!approval) return;
    const current = approval;
    [...$('approvalSheet').querySelectorAll('button')].forEach(b => { b.disabled = true; });
    try {
      await request(current.kind === 'confirm' ? '/v1/confirm' : '/v1/menu', current.kind === 'confirm' ? {id:current.data.id,accepted:value === true} : {id:current.data.id,value});
      if (approval === current) { $('approvalSheet').close(); approval = null; }
    } catch (error) {
      if (approval === current) { $('approvalSheet').close(); approval = null; }
      notice(error.message + ' Confira a confirmação no PC.');
      await refreshState().catch(() => {});
    }
    finally { [...$('approvalSheet').querySelectorAll('button')].forEach(b => { b.disabled = false; }); }
  }

  $('pairForm').onsubmit = async event => {
    event.preventDefault(); $('connectButton').disabled = true; $('connectButton').textContent = 'Conectando…';
    $('cancelAddressChange').disabled = true;
    try {
      const address = $('address').value.trim();
      const url = /^[a-z0-9.-]+(?::\d+)?$/i.test(address)
        ? `http://${address}${address.includes(':') ? '' : ':8765'}`
        : address.replace(/^https?:\/\//i, scheme => scheme.toLowerCase());
      const data = await native('pair', url, $('secret').value);
      if (paired) {
        generation++;
        $('cancelAddressChange').hidden = true;
        showPage('chat');
      }
      endpoint = url; $('address').value = url; $('secret').value = ''; paired = true;
      await applyState(data, true); startPolling();
      await dispatchIncoming();
    } catch (error) { notice(error.message); }
    finally {
      $('connectButton').disabled = $('cancelAddressChange').disabled = false;
      $('connectButton').textContent = 'Conectar';
    }
  };
  $('showSecret').onclick = () => { const show = $('secret').type === 'password'; $('secret').type = show ? 'text' : 'password'; $('showSecret').textContent = show ? 'Ocultar' : 'Ver'; };
  $('messageForm').onsubmit = async event => {
    event.preventDefault();
    if (rich) { await sendRich(); return; }
    const text = $('prompt').value.trim();
    if (!text || !cid || !connected || running() || starting) return;
    $('prompt').blur();
    // A timed-out POST retains its id and text; a retry never creates another turn.
    if (!pendingSend || pendingSend.text !== text || pendingSend.conversation_id !== cid) pendingSend = {
      conversation_id:cid, text, autonomous, request_id:crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`
    };
    const sending = pendingSend;
    starting = true;
    syncSend();
    try {
      const result = await request('/v1/messages', sending);
      pendingSend = null;
      if (cid === sending.conversation_id) {
        $('messageList').append(bubble('user', text));
        if ($('prompt').value.trim() === text) { $('prompt').value = ''; drafts.delete(cid); resizePrompt(); }
        stream = thought = ''; kept = 0; $('thoughtText').textContent = ''; $('thoughtBlock').hidden = true;
        activeRequest = result.status === 'running' ? sending.request_id : null;
        syncComposer(); scrollEnd();
        if (activeRequest) setActivity('Trabalhando no computador…'); else $('activity').hidden = true;
      }
      await refreshState(result.status !== 'running');
    } catch (error) { notice(error.message + ' A mensagem foi mantida; reenviar usa o mesmo pedido.'); }
    finally { starting = false; syncSend(); }
  };
  // Where the textarea grows by itself, skip the forced layout on every key.
  const autoSized = window.CSS?.supports?.('field-sizing', 'content') === true;
  if (autoSized) $('prompt').style.height = 'auto';
  function resizePrompt() {
    if (page !== 'chat') return;
    const prompt = $('prompt'), follow = nearBottom();
    if (!autoSized) {
      prompt.style.height = '0px';
      prompt.style.height = prompt.scrollHeight + 'px';
    }
    if (follow) scrollEnd();
    else syncLatest();
  }
  $('prompt').oninput = () => { resizePrompt(); scheduleSave(); renderMentions(); syncSend(); };
  $('stopButton').onclick = async () => { try {
    const task = (state?.tasks || []).find(t => t.conversation_id === cid && ['queued','running','waiting'].includes(t.status));
    if (rich && task) await request('/v2/tasks', {action: 'cancel', conversation_id: cid, id: task.id});
    else await request('/v1/cancel', {conversation_id:cid}); notice('Interrupção solicitada ao computador.'); } catch (error) { notice(error.message); } };
  function syncOptions() {
    $('modeButton').setAttribute('aria-pressed', String(autonomous));
    const options = [];
    if (autonomous) options.push('Autônomo');
    if (rich && $('deepButton').getAttribute('aria-pressed') === 'true') options.push('Pesquisa profunda');
    if (rich && $('thinking').value) options.push('Pensamento: ' + $('thinking').selectedOptions[0].text);
    $('activeOptions').hidden = !options.length;
    $('activeOptions').textContent = options.join(' · ');
  }
  function syncCapabilities() {
    for (const id of ['workspaceTab', 'composeTools', 'historyTools', 'deepButton', 'thinkingRow']) $(id).hidden = !rich;
    syncRecording();
    syncOptions();
  }
  $('modeButton').onclick = () => { autonomous = !autonomous; syncOptions(); scheduleSave(); };
  $('toolsButton').onclick = $('activeOptions').onclick = () => {
    $('prompt').blur();
    $('toolsSheet').showModal();
  };
  document.querySelectorAll('[data-prompt]').forEach(button => {
    button.onclick = () => {
      const prompt = $('prompt');
      if (!prompt.value.trim()) prompt.value = button.dataset.prompt;
      prompt.focus();
      prompt.oninput();
    };
  });
  $('historyButton').onclick = async () => { if (!paired) return notice('Conecte seu computador primeiro.'); try {
    if ($('historySheet').open) return;
    renderConversations();
    $('historySheet').showModal();
    await refreshState();
    if (rich) { await loadProjectFilter(); await searchConversations(); }
    else renderConversations();
  } catch (e) { notice(e.message); } };
  $('closeHistory').onclick = () => $('historySheet').close(); $('historySearch').oninput = () => {
    if (!rich) return renderConversations();
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => searchConversations().catch(error => notice(error.message)), 180);
  };
  $('newButton').onclick = $('newInHistory').onclick = newChat;
  $('olderButton').onclick = () => loadHistory(true).catch(e => notice(e.message));
  $('chatTab').onclick = () => showPage('chat'); $('computerTab').onclick = () => showPage('computer');
  $('workspaceTab').onclick = () => showPage('workspace');
  $('refreshComputer').onclick = loadComputer;
  $('brand').onclick = $('connectionSettings').onclick = () => { if (!paired) return; $('savedAddress').textContent = endpoint; $('connectionSheet').showModal(); };
  $('closeConnection').onclick = () => $('connectionSheet').close();
  $('reconnectButton').onclick = async () => { $('connectionSheet').close(); await reconnect(); };
  $('changeAddress').onclick = () => {
    $('connectionSheet').close();
    $('address').value = endpoint;
    $('cancelAddressChange').hidden = false;
    showPage('pair');
    $('address').focus();
  };
  $('cancelAddressChange').onclick = () => {
    $('address').value = endpoint;
    $('secret').value = '';
    $('cancelAddressChange').hidden = true;
    showPage('chat');
    startPolling();
  };
  $('forgetButton').onclick = async () => {
    generation++; paired = false; clearTimeout(saveTimer); await saving.catch(() => {});
    await native('forget');
    $('connectionSheet').close(); $('approvalSheet').close(); approval = null;
    state = null; cid = null; activeRequest = pendingSend = null; stream = thought = ''; kept = 0; drafts.clear(); attachments.clear(); pending.clear(); options.clear(); rich = false; catalog = null; sharing = {};
    $('messageList').replaceChildren(); $('prompt').value = ''; endpoint = ''; connection(false, 'Seu computador, por perto'); showPage('pair');
  };
  $('approvalYes').onclick = () => answerApproval(true); $('approvalNo').onclick = () => answerApproval(approval?.kind === 'confirm' ? false : null);
  $('approvalSheet').addEventListener('cancel', event => { event.preventDefault(); answerApproval(approval?.kind === 'confirm' ? false : null); });
  $('customAnswerForm').onsubmit = event => { event.preventDefault(); if ($('customAnswer').value.trim()) answerApproval($('customAnswer').value.trim()); };
  window.mobilePause = () => {
    paused = true; generation++; wakeRetry?.();
    if (rich) { clearTimeout(saveTimer); saveDrafts().catch(() => {}); }
  };
  window.mobileResume = () => { if (!paused) return; paused = false; if (paired && page !== 'pair') reconnect(); };
  window.mobileKeyboard = visible => {
    const follow = nearBottom();
    $('app').classList.toggle('keyboard-open', visible);
    if (page === 'chat' && follow) scrollEnd();
  };
  window.mobileBack = () => {
    const open = topSheet();
    if (open?.id === 'approvalSheet') answerApproval(approval?.kind === 'confirm' ? false : null);
    else if (open) open.close();
    else if (page === 'pair' && !$('cancelAddressChange').hidden) $('cancelAddressChange').click();
    else if (page !== 'chat' && page !== 'pair') showPage('chat');
    else window.VernaNative?.background();
  };
  for (const dialog of document.querySelectorAll('.sheet')) {
    dialog.querySelector('[data-close]')?.addEventListener('click', () => dialog.close());
    dialog.addEventListener('close', () => {
      if ($('notice').parentElement !== dialog || dialog.open) return;
      $('notice').hidden = true;
      document.body.append($('notice'));
    });
  }
  function roleMarkup(target, text) {
    if (!window.DOMPurify || !window.marked) return false;
    const input = String(text);
    const html = window.vernaMath?.parse(input) ?? window.marked.parse(input, {breaks: true, gfm: true});
    const fragment = window.DOMPurify.sanitize(html, {
      RETURN_DOM_FRAGMENT: true,
      ALLOWED_TAGS: ['p', 'br', 'strong', 'em', 'del', 'blockquote', 'ul', 'ol', 'li', 'hr',
        'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'table', 'thead', 'tbody', 'tr', 'th', 'td', 'pre', 'code', 'span', 'a'],
      ALLOWED_ATTR: ['class', 'href', 'start', 'align'], ALLOW_DATA_ATTR: false,
    });
    for (const link of fragment.querySelectorAll('a')) {
      const href = link.getAttribute('href') || '';
      if (/^https?:\/\//i.test(href)) link.onclick = event => {
        event.preventDefault();
        native('copy', href).then(() => notice('Link copiado.')).catch(error => notice(error.message));
      };
      else link.removeAttribute('href');
    }
    target.replaceChildren(fragment);
    target.classList.add('formatted');
    const live = target.id === 'streamText';
    for (const code of target.querySelectorAll('pre code')) {
      // Highlighting waits for the finished message.
      if (live) continue;
      if (code.textContent.length < 20000) {
        try { window.hljs?.highlightElement(code); } catch { /* Keep the code readable. */ }
      }
      const pre = code.parentNode, block = document.createElement('div'), head = document.createElement('div');
      block.className = 'code-block'; head.className = 'code-head';
      const language = /language-([\w+-]+)/.exec(code.className)?.[1];
      head.append(document.createTextNode(language && language !== 'plaintext' ? language : 'código'));
      const copy = iconAction('Copiar código', copyIcon, async () => {
        await native('copy', code.textContent); notice('Código copiado.');
      });
      copy.classList.add('code-copy');
      head.append(copy);
      pre.replaceWith(block);
      block.append(head, pre);
    }
    window.vernaMath?.render(target);
    return true;
  }
  // One observer loads every attachment preview as it scrolls into view.
  const lazyAttachments = new WeakMap();
  const attachmentObserver = window.IntersectionObserver ? new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      attachmentObserver.unobserve(entry.target);
      lazyAttachments.get(entry.target)?.().catch(() => {});
      lazyAttachments.delete(entry.target);
    }
  }, {root: $('messages'), rootMargin: '200px 0px'}) : null;
  function addMessageTools(row, message, conversation) {
    const fileApi = (action, values) => request('/v2/files', {action, conversation_id: conversation, ...values});
    for (const file of message.attachments || []) {
      const slot = workspace.node('div');
      async function show() {
        const meta = await fileApi('attachment', {message_id: message.id, index: file.index});
        const card = workspace.attachmentCard(meta);
        if (meta.artifact_id) card.append(workspace.button('Abrir prévia', () => workspace.showFile(conversation, {id: meta.artifact_id, name: meta.name})));
        if (slot.isConnected) slot.replaceChildren(card);
      }
      const open = workspace.button(file.name, show);
      slot.append(open);
      row.append(slot);
      if (attachmentObserver) { lazyAttachments.set(slot, show); attachmentObserver.observe(slot); }
    }
    const text = () => row.querySelector('.message-content').innerText;
    const actions = workspace.node('div', null, 'message-actions');
    const copyMessage = async () => {
      await native('copy', text()); notice('Mensagem copiada.');
    };
    const isUser = message.role === 'user';
    if (!isUser) {
      actions.append(iconAction('Copiar', copyIcon, copyMessage));
      const key = conversation + ':' + message.id;
      const voice = iconAction('Ouvir', soundIcon, async () => {
        if (playback?.key === key) return stopPlayback();
        if (!text().trim()) return;
        const token = String(++serial);
        playback = {key, token};
        syncPlayback();
        try { await native('speak', text(), token); }
        catch (error) { window.mobileSpeechEnded(token, error.message); }
      });
      voice.dataset.speechKey = key;
      actions.append(voice);
    }
    const more = iconAction('Mais ações da mensagem', moreIcon, () => {
      const items = [];
      if (isUser) items.push(workspace.button('Copiar', async () => {
        $('actionSheet').close();
        await copyMessage();
      }));
      items.push(workspace.button('Copiar Markdown', async () => {
        await native('copy', message.content);
        $('actionSheet').close();
        notice('Markdown copiado.');
      }),
      workspace.button('Ramificar', async () => {
        if (!confirm('Criar uma conversa a partir desta mensagem?')) return;
        const result = await request('/v2/conversations', {action: 'branch', conversation_id: conversation, message_id: message.id});
        $('actionSheet').close();
        await refreshState();
        await selectChat(result.conversation_id);
        if (result.warning) notice(result.warning);
      }));
      showActions('Ações da mensagem', ...items);
    });
    more.setAttribute('aria-haspopup', 'dialog');
    actions.append(more);
    row.append(actions);
    syncPlayback(row);
  }

  function captureDraft() {
    if (!cid) return;
    drafts.set(cid, $('prompt').value);
    options.set(cid, {autonomous, deep: $('deepButton').getAttribute('aria-pressed') === 'true',
      thinking: catalog ? $('thinking').value : options.get(cid)?.thinking || ''});
  }
  function restoreDraft() {
    $('prompt').value = drafts.get(cid) || '';
    const mode = options.get(cid) || {};
    autonomous = !!mode.autonomous;
    $('deepButton').setAttribute('aria-pressed', String(!!mode.deep));
    $('thinking').value = mode.thinking || '';
    syncOptions();
    resizePrompt();
    renderAttachments();
  }
  function saveDrafts() {
    if (!rich || typeof window.VernaNative.saveState !== 'function') return Promise.resolve();
    captureDraft();
    const files = [...attachments].map(([key, values]) => [key, values.map(({thumbnail, text_preview, ...meta}) => meta)]);
    const recent = values => Object.fromEntries([...values].slice(-30));
    const saved = JSON.stringify({cid, rich, drafts: recent(drafts), options: recent(options),
      files: recent(files), pending: recent(pending)});
    saving = saving.catch(() => {}).then(() => native('saveState', saved));
    return saving;
  }
  function scheduleSave() {
    if (!rich) return;
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => saveDrafts().catch(error => notice(error.message)), 250);
  }
  function renderAttachments() {
    const target = $('draftFiles');
    const list = rich ? attachments.get(cid) || [] : [];
    target.hidden = !list.length;
    target.replaceChildren(...list.map(file => {
      const item = workspace.attachmentCard(file);
      item.classList.add('draft-preview');
      item.append(workspace.button('Remover', async () => {
        if (pending.has(cid)) throw new Error('Confira o envio pendente antes de editar os anexos.');
        attachments.set(cid, (attachments.get(cid) || []).filter(other => other.id !== file.id));
        renderAttachments();
        await saveDrafts();
        native('discardFile', file.id).catch(() => {});
      }));
      return item;
    }));
    syncSend();
  }
  function restoreAttachmentPreviews() {
    const current = cid;
    for (const file of attachments.get(current) || []) {
      if (!file.uploaded || file.thumbnail || file.text_preview) continue;
      request('/v2/files', {action: 'staged-preview', conversation_id: current, id: file.id})
        .then(meta => { Object.assign(file, meta); if (current === cid) renderAttachments(); })
        .catch(() => {});
    }
  }
  async function addIncoming(result, destination = cid) {
    if (!destination || !rich) {
      sharing = {files: [...(sharing.files || []), ...(result.files || [])], text: [sharing.text, result.text].filter(Boolean).join('\n'), target: result.target || sharing.target};
      if (result.files?.length || result.text) notice('Conecte a um PC atualizado para continuar com o compartilhamento.');
      return;
    }
    if (result.target) {
      const [type, id, serverInstance] = result.target.split(':', 3);
      await refreshState();
      if (type === 'approvals' && (serverInstance !== state.instance || !Object.values(state.pending || {}).some(item => String(item.id) === id))) {
        notice('Esta solicitação já foi resolvida.');
      }
      else if (type !== 'approvals') await workspace.alert(result.target);
    }
    if (result.errors?.length) notice(result.errors.join(' · '));
    if (!result.text && !result.files?.length) return;
    const list = attachments.get(destination) || [];
    const additions = (result.files || []).slice(0, 30 - list.length);
    const excess = (result.files || []).slice(additions.length);
    for (const file of excess) native('discardFile', file.id).catch(() => {});
    if (excess.length) notice('Selecione até 30 arquivos.');
    attachments.set(destination, [...list, ...additions]);
    if (result.text) {
      const gluing = [destination === cid ? $('prompt').value : drafts.get(destination), result.text].filter(Boolean).join('\n').slice(0, 60000);
      drafts.set(destination, gluing);
      if (destination === cid) { $('prompt').value = gluing; resizePrompt(); }
    }
    if (destination === cid) { showPage('chat'); renderAttachments(); }
    await saveDrafts();
    if (!connected) return;
    for (const item of additions) {
      try { await upload(item, destination); }
      catch (error) { item.reason = error.message; if (destination === cid) renderAttachments(); }
    }
    await saveDrafts();
  }
  async function dispatchIncoming() {
    if (typeof window.VernaNative?.incoming !== 'function') return;
    const saved = sharing;
    sharing = {};
    const result = await native('incoming');
    await addIncoming({
      target: result.target || saved.target, errors: result.errors,
      files: [...(saved.files || []), ...(result.files || [])],
      text: [saved.text, result.text].filter(Boolean).join('\n'),
    });
  }
  async function upload(file, destination) {
    if (!file.uploaded) {
      const meta = await native('uploadFile', destination, file.id, file.name);
      Object.assign(file, meta, {uploaded: true});
      if (destination === cid) renderAttachments();
    }
    if (file.supported === false) throw new Error(file.reason || 'Formato indisponível no PC.');
    return file.id;
  }
  function clearSent(conversation) {
    const previous = pending.get(conversation);
    if (!previous) return;
    pending.delete(conversation);
    const old = attachments.get(conversation) || [];
    const sent = new Set(previous.attachment_ids);
    attachments.set(conversation, old.filter(file => !sent.has(file.id)));
    for (const file of old.filter(file => sent.has(file.id))) native('discardFile', file.id).catch(() => {});
    const text = conversation === cid ? $('prompt').value : drafts.get(conversation) || '';
    if (text.trim() === previous.text) {
      drafts.delete(conversation);
      if (conversation === cid) { $('prompt').value = ''; resizePrompt(); }
    }
    if (conversation === cid) renderAttachments();
    scheduleSave();
  }
  async function recoverRequest() {
    const current = cid, sent = pending.get(current);
    if (!sent || !connected) return false;
    const {record} = await request('/v2/request', {request_id: sent.request_id});
    if (!record) return false;
    if (record.status === 'interrupted') notice('O PC reiniciou durante este envio. Confira o histórico antes de continuar.');
    clearSent(current);
    if (cid === current) {
      if (record.status === 'running') activeRequest = sent.request_id;
      await loadHistory();
    }
    return true;
  }
  async function sendRich() {
    const current = cid;
    const text = $('prompt').value.trim();
    const files = (attachments.get(current) || []).slice();
    if (!current || !connected || running() || starting || (!text && !files.length)) return;
    const turnOptions = {autonomous, deep: $('deepButton').getAttribute('aria-pressed') === 'true',
      thinking: $('thinking').value || null};
    $('prompt').blur();
    starting = true;
    syncSend();
    let posting = false;
    try {
      let payload = pending.get(current);
      if (payload && await recoverRequest()) return;
      if (current !== cid) return;
      if (!payload) {
        const attachment_ids = [];
        for (const file of files) attachment_ids.push(await upload(file, current));
        payload = {conversation_id: current, text, attachment_ids, ...turnOptions, request_id: crypto.randomUUID()};
        pending.set(current, payload);
        await saveDrafts();
      }
      posting = true;
      const result = await request('/v2/messages', payload);
      posting = false;
      clearSent(current);
      if (current === cid && result.status === 'running') activeRequest = payload.request_id;
      await refreshState(current === cid);
      await saveDrafts();
    } catch (error) {
      if (posting && [400, 413].includes(error.status)) { pending.delete(current); scheduleSave(); }
      notice(error.message + ' Seu rascunho foi mantido.');
    }
    finally { starting = false; syncComposer(); }
  }
  async function loadCatalog() {
    const data = await request('/v2/catalog');
    const choice = catalog ? $('thinking').value : options.get(cid)?.thinking || '';
    catalog = data.items;
    $('thinking').replaceChildren(new Option('Padrão do PC', ''),
      ...data.thinking.map(item => new Option(item.label || item.value, item.value)));
    $('thinking').value = data.thinking.some(item => item.value === choice) ? choice : '';
    syncOptions();
  }
  function renderMentions() {
    const target = $('mentions'), prompt = $('prompt');
    const match = /(?:^|\s)@([\w-]*)$/.exec(prompt.value.slice(0, prompt.selectionStart));
    target.hidden = !rich || !match;
    if (target.hidden) return;
    if (!catalog) {
      target.replaceChildren(workspace.button('Carregar ferramentas e skills', async () => { await loadCatalog(); renderMentions(); }));
      return;
    }
    const found = catalog.filter(item => (item.name + ' ' + item.description).toLowerCase().includes(match[1].toLowerCase())).slice(0, 12);
    target.replaceChildren(...found.map(item => workspace.button('@' + item.name + ' · ' + item.description, () => {
      prompt.setRangeText('@' + item.name + ' ', prompt.selectionStart - match[1].length - 1, prompt.selectionStart, 'end');
      target.hidden = true;
      prompt.focus(); resizePrompt(); scheduleSave();
    }, 'conversation-item')));
    if (!found.length) target.textContent = 'Nenhuma ferramenta ou skill encontrada.';
  }
  async function loadProjectFilter() {
    const {items} = await request('/v2/workspace', {action: 'projects'});
    const select = $('historyProject'), previous = select.value || 'all';
    select.replaceChildren(new Option('Todos os projetos', 'all'), new Option('Sem projeto', ''),
      ...items.map(item => new Option(item.name, item.id)));
    select.value = previous;
  }
  async function searchConversations(offset = 0, version = ++searchVersion) {
    const target = $('conversationsList');
    const query = $('historySearch').value;
    const search = $('searchMessages').checked && !!query.trim();
    const data = await request('/v2/conversations', {action: search ? 'search' : 'list',
      query, project_id: $('historyProject').value, offset});
    if (version !== searchVersion) return;
    if (!offset) target.replaceChildren();
    for (const item of data.items) {
      const row = workspace.node('div', null, 'history-row');
      const open = workspace.button(item.titulo, async () => {
        $('historySheet').close();
        await selectChat(item.conversation_id || item.id);
        if (search) {
          await loadHistory(Math.max(0, item.message_index - 12));
          const match = [...$('messageList').children].find(node => node.dataset.id === String(item.message_id));
          if (match) { match.dataset.highlighted = 'true'; match.scrollIntoView({block: 'center'}); }
        }
      }, 'conversation-item' + (!search && item.id === cid ? ' active' : ''));
      open.append(workspace.node('span', search ? item.content : item.preview));
      row.append(open);
      if (!search) {
        const more = iconAction('Opções de ' + item.titulo, moreIcon, () => showActions(item.titulo,
          workspace.button('Renomear', () => {
            $('actionSheet').close();
            $('historySheet').close();
            workspace.form('Renomear conversa', [['title', 'Título', 'text', item.titulo]],
              values => request('/v2/conversations', {action: 'rename', conversation_id: item.id, ...values}));
          }),
          workspace.button('Excluir', async () => {
            if (!confirm('Excluir esta conversa e seu histórico?')) return;
            await request('/v2/conversations', {action: 'delete', conversation_id: item.id});
            $('actionSheet').close();
            if (cid === item.id) {
              drafts.delete(cid); pending.delete(cid); attachments.delete(cid); options.delete(cid);
              cid = null;
              await refreshState(true);
            }
            await searchConversations();
          }, 'danger')));
        more.setAttribute('aria-haspopup', 'dialog');
        row.append(more);
      }
      target.append(row);
    }
    if (data.next_offset != null) {
      const more = workspace.button('Carregar mais', async () => { await searchConversations(data.next_offset, version); more.remove(); });
      target.append(more);
    } else if (!target.children.length) target.append(workspace.node('p', 'Nenhuma conversa encontrada.'));
  }
  function renderHealth(data) {
    const target = $('pcHealth'), card = workspace.node('div', null, 'card health');
    const row = (label, value) => {
      const item = workspace.node('div', null, 'health-row');
      item.append(workspace.node('span', label), workspace.node('span', value));
      card.append(item);
    };
    row('Modelo', data.loaded ? 'Carregado' : 'Sob demanda');
    for (const [name, item] of Object.entries(data.services || {})) row(name, item?.state ?? String(item));
    const memory = value => (value / (1024 ** 3)).toLocaleString('pt-BR', {maximumFractionDigits: 1}) + ' GiB';
    const ram = data.memory || {};
    if (ram.ram_total) {
      row('RAM', memory(ram.ram_used) + ' / ' + memory(ram.ram_total));
      const meter = workspace.node('div', null, 'meter'), fill = workspace.node('i');
      fill.style.width = Math.min(100, Math.round(100 * ram.ram_used / ram.ram_total)) + '%';
      meter.append(fill); card.append(meter);
    }
    for (const item of data.requests || []) {
      const metrics = [
        item.duration_ms != null ? Math.round(item.duration_ms) + ' ms' : '',
        item.tokens_per_second != null ? item.tokens_per_second + ' tok/s' : '',
        item.eval_count != null ? item.eval_count + ' tokens' : '',
      ].filter(Boolean);
      if (metrics.length) row('Última resposta', metrics.join(' · '));
    }
    target.replaceChildren(workspace.node('h2', 'Status do PC'), card);
    updateMonitor('status').catch(() => {});
  }
  async function updateMonitor(action) {
    const {monitoring} = await native('monitor', action);
    $('monitorButton').dataset.active = String(monitoring);
    $('monitorButton').textContent = monitoring ? 'Parar monitoramento' : 'Acompanhar em segundo plano';
  }

  workspace.init({request, native, notice, cid: () => cid, statuses, selectChat, showPage});
  window.mobileIntent = () => { if (paired && !rich) reconnect().then(dispatchIncoming); else dispatchIncoming().catch(error => notice(error.message)); };
  $('deepButton').onclick = () => {
    $('deepButton').setAttribute('aria-pressed', String($('deepButton').getAttribute('aria-pressed') !== 'true'));
    syncOptions();
    scheduleSave();
  };
  $('thinking').onchange = () => { syncOptions(); scheduleSave(); };
  const remoteButton = (id, execute) => { $(id).onclick = async () => {
    $(id).disabled = true;
    try { await execute(); } catch (error) { notice(error.message); }
    finally { $(id).disabled = false; }
  }; };
  remoteButton('attachButton', async () => {
    $('toolsSheet').close();
    const destination = cid; await addIncoming(await native('pick'), destination);
  });
  remoteButton('pasteButton', async () => {
    $('toolsSheet').close();
    const destination = cid;
    const result = await native('clipboard');
    if (!result.text && !result.files?.length && !result.errors?.length) notice('A área de transferência está vazia.');
    await addIncoming(result, destination);
  });
  remoteButton('screenButton', async () => {
    $('toolsSheet').close();
    const destination = cid;
    const file = await request('/v2/files', {action: 'screen', conversation_id: destination});
    await addIncoming({files: [{...file, uploaded: true}]}, destination);
  });
  function syncRecording() {
    const voice = $('voiceButton'), active = recording !== null;
    voice.hidden = !rich && !active;
    voice.setAttribute('aria-label', active ? 'Parar gravação' : 'Ditar');
    voice.dataset.recording = String(active);
    voice.firstElementChild.hidden = active;
    voice.lastElementChild.hidden = !active;
    const status = $('recordingStatus');
    status.hidden = !active && !transcribing;
    const text = active ? 'Gravando ditado…' : transcribing ? 'Transcrevendo no PC…' : '';
    if (status.textContent !== text) status.textContent = text;
    voice.disabled = transcribing || (!connected && !active);
  }
  let microphoneBusy = false;
  $('voiceButton').onclick = async () => {
    if (microphoneBusy || !cid) return;
    const start = recording === null;
    const destination = recording ?? cid;
    microphoneBusy = true;
    if (!start) {
      recording = null;
      transcribing = true;
      syncRecording();
    }
    try {
      const result = await native('microphone', start, destination);
      if (start) recording = destination;
      if (result.text) await addIncoming(result, destination);
    } catch (error) { notice(error.message); }
    finally { microphoneBusy = transcribing = false; syncRecording(); }
  };
  remoteButton('monitorButton', () => updateMonitor($('monitorButton').dataset.active === 'true' ? 'stop' : 'start'));
  $('historyProject').onchange = $('searchMessages').onchange = () => searchConversations().catch(error => notice(error.message));
  $('prompt').addEventListener('paste', async event => {
    const files = [...(event.clipboardData?.files || [])];
    if (!rich || !files.length) return;
    const text = event.clipboardData.getData('text/plain');
    const destination = cid;
    event.preventDefault();
    try {
      const staged = [];
      for (const file of files.slice(0, 30)) {
        if (file.size > 25 * 1024 * 1024) { notice('Arquivo maior que 25 MiB.'); continue; }
        const data = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result.split(',')[1]); reader.onerror = reject;
          reader.readAsDataURL(file);
        });
        staged.push(await native('stageBase64', file.name || 'Imagem colada.png', data));
      }
      await addIncoming({files: staged, text}, destination);
    } catch (error) { notice(error.message || 'Não foi possível colar os arquivos.'); }
  });
  (async () => {
    try {
      const config = await native('config'); endpoint = config.endpoint; paired = config.paired; $('address').value = endpoint;
      if (paired) {
        if (typeof window.VernaNative.loadState === 'function') {
          restored = await native('loadState').catch(() => ({}));
          rich = restored.rich === true;
          syncCapabilities();
          for (const [key, value] of Object.entries(restored.drafts || {})) drafts.set(Number(key), value);
          for (const [key, value] of Object.entries(restored.files || {})) attachments.set(Number(key), value);
          for (const [key, value] of Object.entries(restored.options || {})) options.set(Number(key), value);
          for (const [key, value] of Object.entries(restored.pending || {})) pending.set(Number(key), value);
          cid = restored.cid || null;
          restoreDraft();
        }
        showPage('chat'); await reconnect(); startPolling();
      }
      await dispatchIncoming();
    } catch (error) { if (window.VernaNative) notice(error.message); }
  })();
})();
