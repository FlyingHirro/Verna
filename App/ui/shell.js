/* Shell: what Verna is doing, said where Hiro is looking.
   - Each turn's tool calls appear inline in the conversation as a compact step list.
   - The rail footer names the model and draws the context window as a meter.
   - The header names the open conversation.
   Everything here observes the existing hooks; no model logic lives in this file. */
(() => {
  const el = id => document.getElementById(id);
  const make = (tag, className, text) => {
    const n = document.createElement(tag);
    if (className) n.className = className;
    if (text != null) n.textContent = text;
    return n;
  };
  const seconds = value => value < 10 ? `${value.toFixed(1)} s` : `${Math.round(value)} s`;

  // ---------------------------------------------------------------- tool steps
  const FAILED = new Set(['error', 'blocked', 'declined', 'timeout', 'conflict', 'incomplete']);
  const FAILED_LABEL = {error: 'falhou', blocked: 'bloqueada', declined: 'não autorizada', timeout: 'prazo excedido',
    conflict: 'conflito de acesso', incomplete: 'incompleta', cancelled: 'cancelada'};
  const PREFERRED_ARGS = ['path', 'command', 'argv', 'query', 'url', 'pattern', 'name', 'action', 'prompt', 'text'];
  let turn = null;       // the step list of the turn in progress
  let turnStarted = 0;

  function argumentSummary(raw) {
    if (!raw) return '';
    let text = String(raw);
    try {
      const value = JSON.parse(text);
      if (value && typeof value === 'object' && !Array.isArray(value)) {
        const key = PREFERRED_ARGS.find(k => value[k] != null && value[k] !== '')
          || Object.keys(value).find(k => typeof value[k] === 'string' && value[k]);
        if (key) text = Array.isArray(value[key]) ? value[key].join(' ') : String(value[key]);
        if (key && value.action && key !== 'action') text = `${value.action} ${text}`;
      }
    } catch { /* plain-text arguments */ }
    text = text.replace(/\s+/g, ' ').trim();
    return text.length > 140 ? `${text.slice(0, 139)}…` : text;
  }

  // A new list starts when something else (a reply, a progress note) came after the last one,
  // so the conversation reads in the order things happened.
  function currentTurn() {
    if (turn && turn.card.isConnected) {
      let next = turn.card.nextElementSibling;
      while (next && next.matches('.msg-stream, .msg-thinking')) next = next.nextElementSibling;
      if (!next) return turn;
    }
    const card = make('details', 'turn-activity');
    card.open = true;
    card.dataset.state = 'running';
    const summary = make('summary');
    const title = make('span', 'turn-activity-title', 'Trabalhando');
    const meta = make('span', 'turn-activity-meta');
    summary.append(title, meta);
    const list = make('ol', 'turn-steps');
    card.append(summary, list);
    card.setAttribute('aria-label', 'Etapas desta resposta');
    const scroll = el('chatScroll');
    const stream = [...scroll.querySelectorAll(':scope > .msg-stream')].pop();
    if (stream) stream.before(card); else scroll.append(card);
    turn = {card, title, meta, list, steps: new Map()};
    if (!turnStarted) turnStarted = performance.now();
    return turn;
  }

  function refreshSummary(t) {
    const steps = [...t.steps.values()];
    const running = steps.filter(s => s.dataset.status === 'running' || s.dataset.status === 'waiting').length;
    const failed = steps.filter(s => s.dataset.status === 'error').length;
    const count = `${steps.length} ${steps.length === 1 ? 'etapa' : 'etapas'}`;
    if (t.card.dataset.state === 'running') {
      const waiting = steps.some(s => s.dataset.status === 'waiting');
      t.title.textContent = waiting ? 'Aguardando sua autorização' : running ? 'Trabalhando' : 'Pensando';
      t.meta.textContent = count;
    } else {
      t.title.textContent = failed ? `Usou ferramentas · ${failed} com falha` : 'Usou ferramentas';
      t.meta.textContent = t.elapsed ? `${count} · ${seconds(t.elapsed)}` : count;
    }
  }

  function stepFor(payload) {
    const t = turn;
    if (!t) return null;
    if (payload.call_id && t.steps.has(payload.call_id)) return t.steps.get(payload.call_id);
    const open = [...t.steps.values()].filter(s => s.dataset.tool === payload.nome && s.dataset.status !== 'ok' && s.dataset.status !== 'error');
    return open.length === 1 ? open[0] : null;
  }

  function toolStart(payload) {
    // conversaAtivaId is a top-level let in app.js: shared by name, not a window property.
    const active = typeof conversaAtivaId === 'undefined' ? null : conversaAtivaId;
    if (!payload || (payload.conversation_id != null && active != null && payload.conversation_id !== active)) return;
    const t = currentTurn();
    const key = payload.call_id || `step-${t.steps.size + 1}-${Date.now()}`;
    const item = make('li');
    const step = make('button', 'activity-step');
    step.type = 'button';
    step.dataset.status = 'running';
    step.dataset.tool = payload.nome || 'ferramenta';
    step.dataset.call = key;
    step.title = 'Abrir os detalhes desta etapa no painel';
    const glyph = make('span', 'activity-step-glyph');
    glyph.setAttribute('aria-hidden', 'true');
    const state = make('span', 'sr-only', 'Em execução: ');
    const args = argumentSummary(payload.args);
    step.append(glyph, state, make('span', 'activity-step-name', step.dataset.tool),
      make('span', 'activity-step-args', args), make('span', 'activity-step-time'));
    step.addEventListener('click', () => {
      const card = [...document.querySelectorAll('#executionEvents [data-call]')].find(c => c.dataset.call === key);
      if (card && window.vernaContext?.operation) window.vernaContext.operation(card);
      else window.vernaContext?.open?.('activity');
    });
    item.append(step);
    t.list.append(item);
    t.steps.set(key, step);
    refreshSummary(t);
    if (typeof window.scrollToBottom === 'function') window.scrollToBottom('auto');
  }

  function toolResult(payload) {
    const step = payload && stepFor(payload);
    if (!step) return;
    const status = payload.status || 'returned';
    step.dataset.status = FAILED.has(status) ? 'error' : status === 'cancelled' ? 'stopped' : 'ok';
    const label = FAILED_LABEL[status];
    step.querySelector('.sr-only').textContent = label ? `Etapa ${label}: ` : 'Concluída: ';
    if (label) step.querySelector('.activity-step-args').textContent = label;
    if (Number.isFinite(payload.duration)) step.querySelector('.activity-step-time').textContent = seconds(payload.duration);
    refreshSummary(turn);
  }

  function confirmNeeded(name) {
    if (!turn) return;
    const open = [...turn.steps.values()].filter(s => s.dataset.tool === name && s.dataset.status === 'running');
    if (open.length !== 1) return;
    open[0].dataset.status = 'waiting';
    open[0].querySelector('.sr-only').textContent = 'Aguardando autorização: ';
    refreshSummary(turn);
  }

  // The turn is over: nothing keeps spinning, and the list folds into one line.
  function finishTurn() {
    if (turn) {
      const elapsed = turnStarted ? (performance.now() - turnStarted) / 1000 : 0;
      for (const card of el('chatScroll').querySelectorAll('.turn-activity[data-state="running"]')) {
        card.dataset.state = 'done';
        for (const step of card.querySelectorAll('.activity-step')) {
          if (step.dataset.status === 'running' || step.dataset.status === 'waiting') {
            step.dataset.status = 'stopped';
            step.querySelector('.sr-only').textContent = 'Interrompida: ';
          }
        }
        card.open = [...card.querySelectorAll('.activity-step')].some(s => s.dataset.status === 'error');
      }
      turn.elapsed = elapsed;
      refreshSummary(turn);
    }
    turn = null;
    turnStarted = 0;
  }

  function wrapExperience() {
    const experience = window.vernaExperience;
    if (!experience || experience.__shell) return;
    const wrap = (name, after) => {
      const original = experience[name];
      experience[name] = function (...args) {
        const result = typeof original === 'function' ? original.apply(this, args) : undefined;
        try { after(...args); } catch (error) { console.error('[shell]', name, error); }
        return result;
      };
    };
    wrap('toolStart', toolStart);
    wrap('toolResult', toolResult);
    wrap('confirm', confirmNeeded);
    wrap('generationStart', () => { finishTurn(); turnStarted = performance.now(); });
    wrap('generationEnd', finishTurn);
    experience.__shell = true;
  }
  wrapExperience();
  // A turn can also end without generationEnd (a reload of state, another client): when the
  // page stops being busy, settle whatever is still marked as running.
  new MutationObserver(() => {
    if (!document.body.classList.contains('busy') && turn) finishTurn();
  }).observe(document.body, {attributes: true, attributeFilter: ['class']});
  window.addEventListener('verna:conversation', () => { turn = null; turnStarted = 0; refreshIdentity(); });

  // ---------------------------------------------------------------- context meter
  const usage = el('contextUsage');
  const meter = el('contextMeter');
  function refreshMeter() {
    if (!usage || !meter) return;
    const match = usage.textContent.match(/ctx\s+(\d+)\s*\/\s*(\d+)/);
    const used = match ? Number(match[1]) : 0, max = match ? Number(match[2]) : 0;
    const share = max > 0 ? Math.min(1, used / max) : 0;
    meter.hidden = !match;
    meter.style.setProperty('--fill', `${(share * 100).toFixed(1)}%`);
    meter.dataset.level = share >= .9 ? 'full' : share >= .7 ? 'high' : 'ok';
  }
  if (usage) new MutationObserver(refreshMeter).observe(usage, {childList: true, characterData: true, subtree: true});
  refreshMeter();

  // ---------------------------------------------------------------- model name
  const modelLabel = el('railModel');
  async function refreshModel() {
    if (!modelLabel || !window.pywebview?.api?.status_inferencia) return;
    try {
      const status = await window.pywebview.api.status_inferencia() || {};
      const name = String(status.model || '').split(/[\\/]/).pop().replace(/\.gguf$/i, '');
      const loaded = status.runtime?.loaded;
      modelLabel.textContent = name;
      modelLabel.title = name ? `${name}${loaded === true ? ' · carregado' : loaded === false ? ' · carrega sob demanda' : ''}` : '';
      modelLabel.dataset.loaded = loaded === true ? 'true' : loaded === false ? 'false' : '';
    } catch { modelLabel.textContent = ''; }
  }
  window.addEventListener('pywebviewready', () => setTimeout(refreshModel, 0));
  window.addEventListener('verna:request-finished', refreshModel);
  window.addEventListener('verna:runtime-saved', refreshModel);
  if (window.pywebview?.api) refreshModel();

  // ---------------------------------------------------------------- header identity
  const identity = document.querySelector('.header-identity');
  function refreshIdentity() {
    if (!identity) return;
    const active = document.querySelector('#convList .conv-item.active');
    const title = active?.querySelector('.conv-item-title')?.textContent.trim();
    const caption = active?.querySelector('.conv-item-preview')?.textContent.trim();
    identity.querySelector('strong').textContent = title || 'Nova conversa';
    const captionNode = identity.querySelector('.header-caption');
    if (captionNode) captionNode.textContent = title ? (caption || '') : 'Local, com memória e opinião';
    identity.title = title || '';
  }
  const list = el('convList');
  if (list) new MutationObserver(refreshIdentity).observe(list, {childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['class']});
  refreshIdentity();

  window.vernaShell = {finishTurn, argumentSummary};
})();
