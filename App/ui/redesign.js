/* Navigation preferences and session observations, independent of model logic. */
(() => {
  const el = id => document.getElementById(id);
  const read = (key, fallback) => { try { return JSON.parse(localStorage.getItem(key)) ?? fallback; } catch { return fallback; } };
  const save = (key, value) => { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* optional persistence */ } };
  const node = (tag, text) => { const n = document.createElement(tag); n.textContent = text; return n; };
  function sidebar(collapsed) {
    document.body.classList.toggle('sidebar-collapsed', collapsed);
    el('toggleSidebar').setAttribute('aria-expanded', String(!collapsed));
    el('navigationRail').inert = collapsed;
  }
  sidebar(window.vernaIsCompact() || read('verna.sidebarCollapsed', false));
  el('toggleSidebar').onclick = () => {
    const collapsed = !document.body.classList.contains('sidebar-collapsed');
    sidebar(collapsed); save('verna.sidebarCollapsed', collapsed);
    window.dispatchEvent(new Event('verna:layout'));
  };
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && window.vernaIsCompact() && !document.querySelector('dialog[open]')) {
      sidebar(true); el('toggleSidebar').focus();
    }
  });
  el('openToolPanel').onclick = () => {
    el('toolPanel').open = !el('toolPanel').open;
    el('openToolPanel').setAttribute('aria-expanded', String(el('toolPanel').open));
  };
  el('toolPanel').addEventListener('toggle', () => el('openToolPanel').setAttribute('aria-expanded', String(el('toolPanel').open)));
  // The tool list is a popover over the conversation list: it closes when the
  // choice is made, on Escape (focus returns to its trigger) or a click elsewhere.
  const closeTools = (refocus = false) => {
    if (!el('toolPanel').open) return;
    el('toolPanel').open = false;
    if (refocus) el('openToolPanel').focus();
  };
  document.addEventListener('pointerdown', event => {
    if (!event.target.closest('.rail-tools')) closeTools();
  });
  el('toolPanel').addEventListener('keydown', event => {
    if (event.key === 'Escape') { event.stopPropagation(); closeTools(true); }
  });
  el('toolPanel').addEventListener('click', event => {
    if (event.target.closest('.tool-shortcut > button:first-child')) closeTools();
  });
  el('openToolPanel').setAttribute('aria-controls', 'toolPanel');
  el('openToolPanel').setAttribute('aria-expanded', 'false');
  // Pinned tools sit in the rail as navigation; a new install starts with the
  // three Hiro checks most: tasks, the inbox and what Verna learned.
  let pinned = read('verna.pinnedTools', ['tasks', 'openInbox', 'learning']);
  if (!Array.isArray(pinned)) pinned = [];
  const shortcuts = [...document.querySelectorAll('.workspace-shortcuts > button')];
  const toolIcons = {tasks: 'tasks', memories: 'memory', routines: 'repeat', artifacts: 'box', voice: 'mic',
    learning: 'spark', openReminders: 'bell', openActions: 'history', openInbox: 'inbox'};
  const unread = () => Number((el('inboxCount')?.textContent.match(/\d+/) || [0])[0]);
  function renderPins() {
    el('pinnedTools').replaceChildren();
    for (const source of shortcuts) {
      const key = source.dataset.workspace || source.id;
      const pin = source.parentElement.querySelector('.pin-tool');
      pin.setAttribute('aria-pressed', String(pinned.includes(key)));
      if (!pinned.includes(key)) continue;
      const label = source.dataset.label;
      const b = document.createElement('button'); b.type = 'button'; b.title = `Abrir ${label}`;
      b.dataset.tool = key;
      if (window.vernaIcons) b.append(window.vernaIcons.create(toolIcons[key]));
      b.append(node('span', label));
      if (key === 'openInbox' && unread()) {
        const badge = node('span', String(unread())); badge.className = 'rail-badge';
        badge.setAttribute('aria-label', `${unread()} não visto(s)`); b.append(badge);
      }
      b.onclick = () => source.click(); el('pinnedTools').append(b);
    }
    el('pinnedTools').hidden = !el('pinnedTools').childElementCount;
  }
  if (el('inboxCount')) new MutationObserver(renderPins).observe(el('inboxCount'), {childList: true, characterData: true, subtree: true});
  for (const source of shortcuts) {
    const key = source.dataset.workspace || source.id;
    source.dataset.label = [...source.childNodes].filter(n => n.nodeType === Node.TEXT_NODE).map(n => n.textContent).join('').trim();
    if (window.vernaIcons && toolIcons[key]) source.prepend(window.vernaIcons.create(toolIcons[key]));
    const wrap = document.createElement('div'); wrap.className = 'tool-shortcut'; source.before(wrap); wrap.append(source);
    source.title ||= `Abrir ${source.dataset.label}`;
    const pin = document.createElement('button'); pin.type = 'button'; pin.className = 'pin-tool';
    pin.title = `Fixar ou desafixar ${source.dataset.label}`; pin.setAttribute('aria-label', pin.title);
    pin.append(window.vernaIcons?.create('star') || document.createTextNode('☆'));
    pin.onclick = () => { pinned = pinned.includes(key) ? pinned.filter(k => k !== key) : [...pinned, key]; save('verna.pinnedTools', pinned); renderPins(); };
    wrap.append(pin);
  }
  renderPins();
  el('jumpToLatest').onclick = () => { scrollToBottom('auto', true); el('jumpToLatest').hidden = true; };
  new ResizeObserver(entries => {
    document.documentElement.style.setProperty('--composer-height', `${entries[0].target.getBoundingClientRect().height}px`);
  }).observe(document.querySelector('.composer-wrap'));
  el('openExecution').onclick = () => {
    el('executionPanel').hidden = !el('executionPanel').hidden;
    el('openExecution').setAttribute('aria-expanded', String(!el('executionPanel').hidden));
  };
  el('executionHistory').onclick = () => el('openActions').click();
  let started = null, elapsed = null, firstThought = null, snapshot = {}, cancelRequested = false, liveRate = null;
  const pending = new Map();
  let eventSequence = 0;
  function eventCard(title) {
    const card = document.createElement('details'); card.className = 'execution-event';
    card.dataset.conversation = conversaAtivaId;
    card.append(node('summary', `${new Date().toLocaleTimeString('pt-BR')} · ${title}`));
    el('executionEvents').append(card);
    const old = [...el('executionEvents').children].filter(c => !['running','waiting'].includes(c.dataset.status));
    while (el('executionEvents').childElementCount > 80 && old.length) old.shift().remove();
    return card;
  }
  function showDetails(card, payload) {
    const args = node('pre', payload.args || 'Sem parâmetros registrados');
    const result = node('pre', 'Aguardando resultado'); result.className = 'execution-result';
    const open = node('button', 'Abrir detalhes no painel'); open.type = 'button';
    open.onclick = () => window.vernaContext?.operation(card);
    card.append(node('p', 'Execução de ferramenta · detalhes retornados pelo backend.'), node('strong', 'Parâmetros'), args, node('strong', 'Resultado'), result, open);
  }
  window.addEventListener('verna:conversation', () => {
    for (const card of el('executionEvents').children) card.hidden = card.dataset.conversation !== String(conversaAtivaId);
  });
  window.vernaExperience = {
    confirm(name) {
      const matches = [...pending.values()].filter(c => c.dataset.tool === name);
      if (matches.length === 1) { matches[0].dataset.status = 'waiting'; matches[0].querySelector('summary').textContent = `${name} · Aguardando autorização`; }
    },
    status(kind, text) { el('executionState').textContent = pending.size ? `${text} · ${pending.size} em execução` : text; },
    toolStart(payload) {
      const card = eventCard(`Executando ferramenta · ${payload.nome}`);
      card.dataset.status = 'running'; card.dataset.tool = payload.nome;
      card.dataset.call = payload.call_id || `legacy-${++eventSequence}`;
      showDetails(card, payload);
      pending.set(card.dataset.call, card);
      el('executionState').textContent = `${pending.size} ferramenta(s) em execução`;
    },
    toolResult(payload) {
      const matches = [...pending.values()].filter(c => c.dataset.tool === payload.nome);
      const card = payload.call_id ? pending.get(payload.call_id) : matches.length === 1 ? matches[0] : null;
      const statuses = {returned: 'Retornou · efeito externo não verificado', error: 'Falhou', blocked: 'Bloqueada', declined: 'Não autorizada', cancelled: 'Cancelada', timeout:'Prazo excedido', conflict:'Conflito de acesso', incomplete:'Incompleta'};
      if (card) {
        pending.delete(card.dataset.call); card.dataset.status = payload.status || 'returned';
        const duration = Number.isFinite(payload.duration) ? ` · ${payload.duration.toFixed(2)} s` : '';
        card.querySelector('summary').textContent = `${payload.nome} · ${statuses[card.dataset.status] || card.dataset.status}${duration}`;
        card.querySelector('.execution-result').textContent = payload.resultado || 'Resultado vazio';
        const visual = payload.browser_visual;
        if (visual && typeof visual.image === 'string' && /^data:image\/jpeg;base64,[A-Za-z0-9+/=]+$/.test(visual.image)) {
          card.querySelector('.browser-visual')?.remove();
          const figure = document.createElement('figure'); figure.className = 'browser-visual';
          const image = document.createElement('img'); image.src = visual.image;
          image.alt = 'Tela capturada do navegador da Verna'; image.loading = 'lazy';
          const state = visual.analysis_status === 'ok' ? 'Analisada pela visão'
            : visual.analysis_status === 'partial' ? 'Análise visual parcial' : 'Capturada · análise indisponível';
          figure.append(node('strong', `Navegador · ${state}`), image,
            node('figcaption', visual.description || 'Captura da página atual'));
          card.querySelector('.execution-result').before(figure);
        }
      } else eventCard(`${payload.nome} · Resultado sem identificador de chamada`);
    },
    generationStart() { started = performance.now(); cancelRequested = false; elapsed = firstThought = liveRate = null; eventCard('Solicitação enviada · Pensando'); },
    liveRate(rate) { liveRate = rate; if (el('inferencePanel').open) renderMetrics(); },
    cancelRequested() { cancelRequested = true; eventCard('Interrupção solicitada ao backend'); },
    firstThought() { if (started !== null && firstThought === null) firstThought = (performance.now() - started) / 1000; },
    generationEnd(state) {
      if (started !== null) elapsed = (performance.now() - started) / 1000;
      started = null; eventCard(cancelRequested && state !== 'Erro' ? 'Solicitação encerrada após pedido de interrupção' : state);
      window.dispatchEvent(new Event('verna:request-finished'));
      renderMetrics();
    }
  };
  // undefined: profile saved before detection existed; null: the GGUF records no imatrix.
  const imatrix = info => info === undefined ? 'Não lida · selecione o modelo de novo nas Configurações'
    : info === null ? 'Não usada na quantização'
    : ['Aplicada na quantização', info.dataset || info.file, info.chunks && `${info.chunks} chunks`, info.entries && `${info.entries} tensores`, info.companion && `${info.companion} na pasta do modelo`].filter(Boolean).join(' · ');
  function renderMetrics() {
    const state = {ready: 'Disponível', configured: 'Configurado · carregamento sob demanda', pending: 'Aguardando inicialização', error: 'Erro', stopped: 'Encerrado'};
    const backend = snapshot.backend === 'strata' ? 'Strata' : 'llama.cpp';
    const last = snapshot.requests?.[0];
    const rate = last?.eval_duration > 0 && Number.isFinite(last?.eval_count) ? last.eval_count / (last.eval_duration / 1e9) : null;
    const runtime = snapshot.runtime || {}, memory = snapshot.memory || {};
    const gib = bytes => Number.isFinite(bytes) ? `${(bytes / 1073741824).toFixed(2)} GiB` : 'Sem leitura';
    const context = runtime.context_window ?? last?.context_window ?? last?.options?.num_ctx;
    const rows = [
      ['Modelo configurado', snapshot.model || 'Indisponível'],
      [`Motor ${backend}`, typeof runtime.loaded === 'boolean' ? (runtime.loaded ? 'Carregado' : 'Descarregado · carregamento sob demanda') : state[snapshot.engine] || snapshot.engine || 'Indisponível'],
      ['Duração da solicitação', elapsed === null ? 'Indisponível' : `${elapsed.toFixed(2)} s (inclui ferramentas)`],
      ['Primeiro trecho de pensamento', firstThought === null ? 'Indisponível' : `${firstThought.toFixed(2)} s após envio`],
      ['Última chamada ao modelo', last ? `${last.model} · ${last.status} · ${(last.duration_ms / 1000).toFixed(2)} s` : 'Indisponível'],
      ['Tokens de entrada / saída', last ? `${last.prompt_eval_count ?? '—'} / ${last.eval_count ?? '—'}` : 'Indisponível'],
      ['Tokens por segundo', started !== null && liveRate != null ? `${liveRate.toFixed(2)} (ao vivo)` : rate == null ? 'Sem medição de geração nesta chamada' : rate.toFixed(2)], ['Janela de contexto', context == null ? 'Sem modelo configurado' : `${context} tokens${runtime.loaded === false ? ' (configurada)' : ''}`],
      ['Tempo até primeiro token', last?.first_token_ms == null ? 'Indisponível' : `${last.first_token_ms.toFixed(0)} ms`],
      ['RAM do sistema', `${gib(memory.ram_used)} / ${gib(memory.ram_total)}`],
      ['VRAM dedicada do sistema', `${gib(memory.vram_used)} / ${gib(memory.vram_total)}`],
      ['RAM do processo do modelo', Number.isFinite(runtime.runner_ram) ? gib(runtime.runner_ram) : runtime.loaded === false ? 'Modelo descarregado' : 'Sem leitura'],
      ['Quantização', runtime.quantization || 'Não informada pelo modelo'],
      ['Matriz de importância (imatrix)', imatrix(runtime.imatrix)]
    ];
    el('inferenceMetrics').replaceChildren();
    for (const [label, value] of rows) el('inferenceMetrics').append(node('dt', label), node('dd', value));
  }
  async function refreshMetrics() {
    el('refreshInference').disabled = true;
    try { snapshot = await window.pywebview?.api.status_inferencia() || {}; }
    catch { snapshot = {}; }
    finally { renderMetrics(); el('refreshInference').disabled = false; }
  }
  el('openInference').onclick = () => { el('inferencePanel').showModal(); refreshMetrics(); };
  el('closeInference').onclick = () => el('inferencePanel').close();
  el('refreshInference').onclick = refreshMetrics;
  const voice = el('voiceBtn');
  const updateVoice = () => voice.setAttribute('aria-pressed', String(voice.classList.contains('recording')));
  new MutationObserver(updateVoice).observe(voice, {attributes: true, attributeFilter: ['class']}); updateVoice();
  el('statusText').setAttribute('role', 'status');
})();
