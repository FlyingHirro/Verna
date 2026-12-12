/* The inspector reads persisted observations; selecting a row never runs a tool. */
(() => {
  const el = id => document.getElementById(id);
  const node = (tag, text, cls) => {
    const n = document.createElement(tag); if (text != null) n.textContent = text;
    if (cls) n.className = cls; return n;
  };
  const panes = {plan: el('contextPlan'), changes: el('contextChanges'), browser: el('contextBrowser')};
  const statuses = {returned:'Retornou', started:'Em execução', error:'Falhou', blocked:'Bloqueada', declined:'Não autorizada', cancelled:'Cancelada', interrupted:'Interrompida', timeout:'Prazo excedido', conflict:'Conflito', incomplete:'Incompleta', running:'Em andamento', queued:'Na fila', waiting:'Aguardando', completed:'Concluída'};
  const actions = {write:'Escrita', append:'Acréscimo', edit:'Edição', move:'Movido', rename:'Renomeado', delete:'Exclusão', mkdir:'Pasta'};
  let pages = new Map(), version = 0, busy = false, message = '', selected = null, selectedTab = null, rendered = '';
  let undoTask = '', confirmingUndo = false, undoResult = null;
  let undoFiles = new Set();
  const visible = () => !el('resultPreview').hidden && Object.hasOwn(panes, vernaContext.active);
  function button(text, run, cls) {
    const b = node('button', text, cls); b.type = 'button'; b.onclick = run; return b;
  }
  function data() {
    const all = [...pages.values()];
    const task = pages.get('latest')?.task;
    const plans = all.map(p => p.plan).filter(p => p && (!task || p.started >= (task.started || 0)));
    const changes = new Map(), browsers = new Map();
    for (const page of all) {
      for (const change of page.changes || []) if (!changes.has(change.id)) changes.set(change.id, change);
      for (const browser of page.browsers || []) if (!browsers.has(browser.id)) browsers.set(browser.id, browser);
    }
    return {task, plan: plans.sort((a,b) => b.id-a.id)[0],
      undoTasks: pages.get('latest')?.undo_tasks || [],
      changes: [...changes.values()].sort((a,b) => b.id-a.id), browsers: [...browsers.values()].sort((a,b) => b.id-a.id)};
  }
  const time = value => new Date(value * 1000).toLocaleString('pt-BR', {dateStyle:'short', timeStyle:'short'});
  function shell(pane, title, hint) {
    pane.replaceChildren();
    const heading = node('div', null, 'inspector-heading');
    heading.append(node('h3', title), button(busy ? 'Atualizando…' : 'Atualizar', () => refresh(), 'inspector-refresh'));
    heading.querySelector('button').disabled = busy;
    pane.append(heading, node('p', hint, 'inspector-hint'));
    if (message) { const error = node('p', message, 'activity-error'); error.setAttribute('role','alert'); pane.append(error); }
    return pane;
  }
  function empty(pane, title, hint) {
    const box = node('div', null, 'inspector-empty'); box.append(node('strong', title), node('p', hint)); pane.append(box);
  }
  function history(pane) {
    const last = [...pages.values()].at(-1);
    if (last?.next_before) {
      const more = button('Carregar registros anteriores', () => refresh(last.next_before), 'inspector-more');
      more.disabled = busy; pane.append(more);
    }
  }
  function renderPlan(state) {
    const pane = shell(panes.plan, 'Plano da tarefa', 'Etapas declaradas pela Verna nesta conversa.');
    const task = state.task;
    if (task) {
      const card = node('article', null, 'inspector-objective');
      card.append(node('span', statuses[task.status] || task.status || 'Tarefa', 'inspector-kicker'), node('p', task.objective));
      const delivery = [task.response_delivered ? 'Resposta entregue' : '',
        {verified:task.suite_passed ? 'Testes da suíte passaram' : 'Alterações verificadas', unverified:'Ação não verificada'}[task.verification]].filter(Boolean);
      if (delivery.length) card.append(node('small', delivery.join(' · ')));
      if (task.verification_detail) {
        card.append(node('p', task.verification_detail, 'inspector-hint'));
      }
      const expected = task.expected_outputs?.length ? task.expected_outputs : state.plan?.outputs;
      if (expected?.length) {
        const label = task.expected_outputs?.length ? (task.verified_count + ' de ' + expected.length + ' saídas conferidas') : 'Saídas previstas';
        card.append(node('p', label + ' · ' + expected.join(', '), 'inspector-hint'));
      }
      if (task.step) card.append(node('small', task.step));
      pane.append(card);
    }
    const steps = state.plan?.steps || [];
    if (steps.length) {
      const done = steps.filter(s => s.status === 'completed').length;
      const summary = node('div', null, 'inspector-progress');
      const meter = node('progress'); meter.max = steps.length; meter.value = done;
      meter.setAttribute('aria-label', 'Etapas concluídas');
      summary.append(node('span', `${done} de ${steps.length} etapas concluídas`), meter); pane.append(summary);
      if (state.plan.explanation) pane.append(node('p', state.plan.explanation, 'inspector-hint'));
      const list = node('ol', null, 'inspector-steps');
      for (const step of steps) {
        const item = node('li'); item.dataset.status = step.status;
        const symbol = node('span', step.status === 'completed' ? '✓' : step.status === 'in_progress' ? '◉' : '○', 'step-symbol');
        symbol.setAttribute('aria-hidden','true');
        const text = node('div'); text.append(node('span', step.step), node('small', {completed:'Concluída',in_progress:'Em andamento',pending:'Pendente'}[step.status] || step.status));
        item.append(symbol, text); list.append(item);
      }
      pane.append(list);
    } else empty(pane, 'Nenhum plano registrado', 'As etapas aparecem quando a Verna registra um plano para a tarefa.');
    if (task?.pending?.length) {
      pane.append(node('h4', 'Pendências declaradas')); const list = node('ul', null, 'inspector-pending');
      task.pending.forEach(text => list.append(node('li', text))); pane.append(list);
    }
    history(pane);
  }
  function renderChanges(state) {
    const pane = shell(panes.changes, 'Alterações de arquivos', 'Operações registradas nesta conversa. “Retornou” indica resposta da ferramenta.');
    if (state.undoTasks.length) renderUndo(pane, state.undoTasks);
    if (!state.changes.length) empty(pane, 'Nenhuma alteração registrada', 'Escritas, edições e outras operações de arquivo aparecerão aqui.');
    else {
      if (!state.changes.some(c => c.id === selected)) selected = state.changes[0].id;
      const list = node('div', null, 'inspector-file-list'); list.setAttribute('aria-label', 'Operações de arquivo');
      for (const change of state.changes) {
        const b = button('', () => { selected = change.id; render(); }, 'inspector-file');
        b.setAttribute('aria-pressed', String(change.id === selected));
        b.append(node('strong', String(change.path).split(/[\\/]/).pop() || 'Arquivo'),
          node('small', `${actions[change.action] || change.action} · ${change.preview ? 'Simulação · ' : ''}${statuses[change.status] || change.status}`));
        b.title = change.path; list.append(b);
      }
      pane.append(list);
      const change = state.changes.find(c => c.id === selected);
      const detail = node('article', null, 'inspector-change');
      detail.append(node('p', change.path, 'inspector-path'), node('small', `${change.tool} · ${time(change.started)}`));
      if (change.undo) {
        const note = {changed:'Alteração observada · original registrado', restored:'Desfeita',
          unavailable:'Restauração indisponível', pending:'Alteração sem verificação final',
          restoring:'Restauração sem verificação final'}[change.undo.state];
        if (note) detail.append(node('p', [note, change.undo.detail].filter(Boolean).join(' · '), 'inspector-hint'));
      }
      if (change.destination) detail.append(node('p', `Destino: ${change.destination}`, 'inspector-path'));
      if (change.diff != null) {
        const lines = change.diff.split('\n');
        const plus = lines.filter(l => l.startsWith('+') && !l.startsWith('+++')).length;
        const minus = lines.filter(l => l.startsWith('-') && !l.startsWith('---')).length;
        const stats = node('p', null, 'inspector-diff-stats');
        stats.append(node('span', `+${plus}`, 'diff-add-count'), node('span', `−${minus}`, 'diff-remove-count'));
        if (change.diff_truncated) stats.append(node('small', 'Trecho parcial'));
        detail.append(stats);
        const code = node('pre', null, 'inspector-diff'); code.setAttribute('aria-label','Diferenças retornadas pela ferramenta');
        for (const line of lines) code.append(node('span', line || ' ', line.startsWith('@@') ? 'diff-hunk' : line.startsWith('+') ? 'diff-add' : line.startsWith('-') ? 'diff-remove' : 'diff-context'));
        detail.append(code);
      } else detail.append(node('p', 'Esta operação não forneceu um diff.', 'inspector-hint'));
      const raw = node('details', null, 'inspector-raw'); raw.append(node('summary', 'Resultado da ferramenta'), node('pre', change.result));
      detail.append(raw); pane.append(detail);
    }
    history(pane);
  }
  function renderUndo(pane, tasks) {
    if (!tasks.some(t => t.id === undoTask)) {
      undoTask = tasks[0].id; undoFiles.clear(); confirmingUndo = false;
    }
    const task = tasks.find(t => t.id === undoTask);
    const card = node('article', null, 'inspector-change');
    card.dataset.undoControls = '';
    card.append(node('h4', 'Desfazer alterações de uma tarefa'));
    const picker = node('select');
    picker.setAttribute('aria-label', 'Tarefa para desfazer');
    picker.disabled = busy;
    for (const item of tasks) {
      const option = node('option', `${time(item.started)} · ${item.objective.slice(0, 100)}`);
      option.value = item.id; picker.append(option);
    }
    picker.value = undoTask;
    picker.onchange = () => { undoTask = picker.value; undoFiles.clear(); confirmingUndo = false; undoResult = null; render(); };
    card.append(picker);
    if (task.active) card.append(node('p', 'A restauração fica disponível quando a tarefa termina.', 'inspector-hint'));
    if (task.restored) card.append(node('p', `Alterações desfeitas em ${task.restored} arquivo(s).`, 'inspector-hint'));
    if (task.unavailable.length) {
      const unavailable = node('details');
      unavailable.append(node('summary', `${task.unavailable.length} operação(ões) sem restauração disponível`));
      for (const item of task.unavailable) unavailable.append(node('p',
        `${item.path} · ${item.detail || 'O app não confirmou o estado final da operação.'}`, 'inspector-path'));
      card.append(unavailable);
    }
    if (task.files.length && !task.active) {
      const chosen = task.files.filter(path => undoFiles.has(path));
      const files = node('ul', null, 'inspector-pending');
      if (confirmingUndo) {
        chosen.forEach(path => files.append(node('li', path, 'inspector-path')));
        card.append(node('p', 'A Verna vai restaurar o conteúdo anterior e remover arquivos criados por esta tarefa. Ajustes posteriores conflitantes serão preservados.'), files);
        const confirm = button('Confirmar restauração', () => {
          if (chosen.length) restoreFiles(task.id, chosen);
        });
        if (!chosen.length) confirm.dataset.unavailable = '';
        const cancel = button('Cancelar', () => { confirmingUndo = false; render(); });
        card.append(confirm, cancel);
      } else {
        const undo = button('Revisar restauração', () => { if (undoFiles.size) { confirmingUndo = true; render(); } });
        function updateUndoButton() {
          undo.toggleAttribute('data-unavailable', !task.files.some(path => undoFiles.has(path)));
          undo.disabled = busy || undo.hasAttribute('data-unavailable');
        }
        for (const path of task.files) {
          const item = node('li'), label = node('label', null, 'inspector-path'), checkbox = node('input');
          checkbox.type = 'checkbox'; checkbox.checked = undoFiles.has(path);
          checkbox.onchange = () => {
            if (checkbox.checked) undoFiles.add(path);
            else undoFiles.delete(path);
            updateUndoButton();
          };
          label.append(checkbox, document.createTextNode(path)); item.append(label); files.append(item);
        }
        updateUndoButton();
        card.append(files, undo);
      }
    }
    if (undoResult?.task_id === task.id) {
      const report = node('div'); report.setAttribute('role', 'status');
      for (const file of undoResult.files) report.append(node('p',
        `${{restored:'Desfeito', conflict:'Conflito', error:'Erro', unavailable:'Indisponível'}[file.status]} · ${file.path}${file.detail ? ' · ' + file.detail : ''}`,
        'inspector-path'));
      if (!undoResult.files.length) report.append(node('p', 'Nenhum arquivo pendente de restauração.'));
      card.append(report);
    }
    pane.append(card);
  }
  async function restoreFiles(id, files) {
    if (busy) return;
    const ticket = ++version, cid = conversaAtivaId;
    busy = true; confirmingUndo = false; message = ''; render();
    try {
      const result = await vernaWorkspace.call('task_restore_files', {conversation_id:cid, id, files});
      if (ticket !== version || cid !== conversaAtivaId) return;
      undoResult = result;
      for (const file of result.files) if (file.status === 'restored') undoFiles.delete(file.path);
      const latest = await vernaWorkspace.call('context_activity', {conversation_id:cid});
      if (ticket !== version || cid !== conversaAtivaId) return;
      pages = new Map([['latest', latest]]);
    } catch (error) { if (ticket === version) message = error.message || String(error); }
    finally { if (ticket === version) { busy = false; render(); } }
  }
  function renderBrowser(state) {
    const pane = shell(panes.browser, 'Páginas do navegador', 'Últimas abas observadas no navegador da Verna nesta conversa.');
    const sessions = new Map();
    for (const observation of state.browsers) if (!sessions.has(observation.session)) sessions.set(observation.session, observation);
    const tabs = [...sessions.values()].filter(s => !s.closed).flatMap(s => (s.tabs || []).map(t => ({...t, session:s.session, observed:s.started, title:t.url === s.url ? s.title : null})));
    if (!tabs.length) empty(pane, 'Nenhuma página observada', 'As abas aparecem depois que a Verna usa o navegador. Sessões encerradas saem da lista.');
    else {
      if (!tabs.some(t => `${t.session}:${t.tab_id ?? t.tab}` === selectedTab)) selectedTab = `${tabs[0].session}:${tabs[0].tab_id ?? tabs[0].tab}`;
      for (const tab of tabs) {
        const key = `${tab.session}:${tab.tab_id ?? tab.tab}`;
        const card = node('article', null, 'inspector-browser-card');
        const b = button('', () => { selectedTab = key; render(); }, 'inspector-browser-tab');
        b.setAttribute('aria-expanded', String(key === selectedTab));
        let title = tab.title;
        if (!title) { try { title = new URL(tab.url).hostname || tab.url; } catch { title = tab.url || 'Página'; } }
        b.append(node('small', `Aba ${Number(tab.tab) + 1}${tab.active ? ' · Ativa na observação' : ''}`), node('strong', title), node('span', tab.url, 'inspector-url'));
        card.append(b);
        if (key === selectedTab) {
          card.append(node('p', `Observada em ${time(tab.observed)}`, 'inspector-hint'), button('Copiar endereço', () => vernaWorkspace.copy(tab.url)));
        }
        pane.append(card);
      }
    }
    history(pane);
  }
  function render() {
    if (!visible()) return;
    const pane = panes[vernaContext.active], state = data();
    const signature = () => JSON.stringify([vernaContext.active, state, message, selected, selectedTab,
      undoTask, confirmingUndo, undoResult, [...pages.values()].at(-1)?.next_before]);
    if (rendered !== signature()) {
      const scroll = pane.scrollTop;
      const rawOpen = pane.querySelector('.inspector-raw')?.open;
      ({plan:renderPlan, changes:renderChanges, browser:renderBrowser})[vernaContext.active](state);
      if (rawOpen && pane.querySelector('.inspector-raw')) pane.querySelector('.inspector-raw').open = true;
      pane.scrollTop = scroll; rendered = signature();
    }
    const update = pane.querySelector('.inspector-refresh');
    if (update) { update.disabled = busy; update.textContent = busy ? 'Atualizando…' : 'Atualizar'; }
    const more = pane.querySelector('.inspector-more'); if (more) more.disabled = busy;
    pane.querySelectorAll('[data-undo-controls] :is(button, select, input)').forEach(control => {
      control.disabled = busy || control.hasAttribute('data-unavailable');
    });
  }
  async function refresh(before = null) {
    if (!visible() || busy || !conversaAtivaId) return;
    const ticket = ++version, cid = conversaAtivaId;
    busy = true; message = ''; render();
    try {
      const result = await vernaWorkspace.call('context_activity', {conversation_id:cid, before});
      if (ticket !== version || cid !== conversaAtivaId) return;
      pages.set(before ?? 'latest', result); message = '';
    } catch (error) { if (ticket === version) message = error.message || String(error); }
    finally { if (ticket === version) { busy = false; render(); } }
  }
  window.addEventListener('verna:context-open', () => { render(); refresh(); });
  window.addEventListener('verna:conversation', () => {
    version++; busy = false; message = ''; pages = new Map(); selected = selectedTab = null; rendered = '';
    undoTask = ''; undoFiles.clear(); confirmingUndo = false; undoResult = null;
    Object.values(panes).forEach(p => p.replaceChildren());
    render(); refresh();
  });
  window.addEventListener('verna:request-finished', () => refresh());
  setInterval(() => { if (!document.hidden) refresh(); }, 3000);
})();
