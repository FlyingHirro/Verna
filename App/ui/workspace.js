/* Desktop workspace. All user/model text is inserted as text, never executable HTML. */
(() => {
  const el = id => document.getElementById(id);
  const node = (tag, text, cls) => { const n = document.createElement(tag); if (text != null) n.textContent = text; if (cls) n.className = cls; return n; };
  const panel = el('workspacePanel'), content = el('workspaceContent');
  let state = null, view = '', memoryOffset = 0, memoryQuery = '', refreshing = false;
  let recording = false, recordTimer = null, refreshTimer = null, editing = false;
  function error(message = '') { el('workspaceError').textContent = message; el('workspaceError').hidden = !message; }
  const notices = new Map();
  function toast(text, options = {}) {
    const type = options.type || 'info', key = type + ':' + text;
    const target = el('workspaceToast'); target.hidden = false;
    if (notices.has(key)) { const entry = notices.get(key); entry.count++; entry.card.dataset.count = entry.count; return entry.card; }
    const card = node('article', null, `toast-item toast-${type}`);
    card.setAttribute('role', type === 'error' ? 'alert' : 'status');
    const labels = {info:'Informação', success:'Concluído', warning:'Aviso', error:'Erro'};
    card.append(node('strong', labels[type] || labels.info), node('span', text, 'toast-message'));
    const dismiss = node('button', '×'); dismiss.type = 'button'; dismiss.setAttribute('aria-label', 'Dispensar notificação');
    const entry = {card, count:1, timer:null}; notices.set(key, entry);
    const remove = () => { clearTimeout(entry.timer); notices.delete(key); card.remove(); target.hidden = !target.childElementCount; };
    dismiss.onclick = remove; card.append(dismiss); target.append(card);
    const transient = type !== 'error' && !options.persistent;
    if (transient) entry.timer = setTimeout(remove, type === 'warning' ? 8000 : 5000);
    // Keep critical notices until acknowledged; bound only transient entries.
    const expendable = [...notices.values()].filter(n => !n.card.classList.contains('toast-error'));
    if (expendable.length > 3) { const first = expendable[0]; first.card.querySelector('button').click(); }
    return card;
  }
  async function call(action, args = {}) {
    if (!window.pywebview?.api?.workspace) throw new Error('Reinicie a Verna para carregar os novos recursos.');
    const reply = await window.pywebview.api.workspace(action, {conversation_id: conversaAtivaId, ...args});
    if (!reply.ok) throw new Error(reply.error);
    return reply.data;
  }
  function button(label, run) {
    const b = node('button', label); b.type = 'button';
    b.addEventListener('click', async () => { b.disabled = true; error(); try { await run(); } catch (e) { error(String(e.message || e)); toast(String(e.message || e), {type:'error'}); } finally { b.disabled = false; } });
    return b;
  }
  function field(form, label, name, value = '', type = 'text') {
    const wrap = node('label', label); const input = node(type === 'textarea' ? 'textarea' : 'input');
    if (type !== 'textarea') input.type = type;
    input.name = name; input.value = value ?? ''; wrap.append(input); form.append(wrap); return input;
  }
  function select(form, label, name, values, selected) {
    const wrap = node('label', label), input = node('select'); input.name = name;
    for (const [value, text] of values) { const option = node('option', text); option.value = value; input.append(option); }
    input.value = selected ?? values[0]?.[0]; wrap.append(input); form.append(wrap); return input;
  }
  function formSubmit(form, label, run) {
    const save = node('button', label); save.type = 'submit'; form.append(save);
    form.addEventListener('submit', async e => { e.preventDefault(); save.disabled = true; error(); try { await run(); } catch (err) { error(String(err.message || err)); } finally { save.disabled = false; } });
  }
  function card(title) { const c = node('article', null, 'workspace-card'); c.append(node('strong', title)); content.append(c); return c; }
  function projectOptions() { return [['', 'Sem projeto'], ...(state?.projects || []).map(p => [p.id, p.name + (p.archived ? ' (arquivado)' : '')])]; }
  async function refresh() {
    if (refreshing || !window.pywebview?.api?.workspace || !conversaAtivaId) return;
    refreshing = true;
    const cid = conversaAtivaId;
    try {
      const next = await call('state'); if (cid !== conversaAtivaId) return;
      state = next;
      const filter = el('projectFilter'), selected = filter.value;
      filter.replaceChildren();
      for (const [value, title] of [['all', 'Todas as conversas'], ...projectOptions()]) { const o = node('option', title); o.value = value; filter.append(o); }
      filter.value = [...filter.options].some(o => o.value === selected) ? selected : 'all';
      renderizarConversas(conversasCache);
      if (panel.open && !editing && ['tasks', 'artifacts', 'routines'].includes(view)) renderCurrent();
    } catch (e) { toast(e.message, {type:'error'}); } finally { refreshing = false; if (cid !== conversaAtivaId) refresh(); }
  }
  async function open(which) {
    view = which; error(); await refresh();
    const names = {projects: 'Projetos', memories: 'Memórias', tasks: 'Tarefas', routines: 'Rotinas', artifacts: 'Resultados', voice: 'Voz local', learning: 'Aprendizado'};
    el('workspaceTitle').textContent = names[which];
    if (!panel.open) panel.showModal();
    await renderCurrent();
  }
  async function renderCurrent() {
    editing = false;
    const opened = new Set([...content.querySelectorAll('details[open]')].map(d => d.dataset.id));
    content.replaceChildren();
    if (view === 'projects') renderProjects();
    if (view === 'memories') await renderMemories();
    if (view === 'tasks') renderTasks();
    if (view === 'routines') renderRoutines();
    if (view === 'artifacts') renderArtifacts();
    if (view === 'voice') await renderVoice();
    if (view === 'learning') await renderLearning();
    for (const d of content.querySelectorAll('details')) d.open = opened.has(d.dataset.id);
  }
  function renderProjects() {
    const move = node('form', null, 'workspace-form');
    const target = select(move, 'Projeto da conversa atual', 'project', projectOptions(), state?.project_id || '');
    formSubmit(move, 'Mover conversa', async () => { await call('project_assign', {project_id: target.value}); await refresh(); renderizarConversas(await window.pywebview.api.listar_conversas()); toast('Conversa movida'); });
    content.append(move, button('Novo projeto', () => projectEditor()));
    for (const p of state?.projects || []) {
      const c = card(p.name + (p.archived ? ' · arquivado' : '')); c.append(node('p', p.folder || 'Sem pasta vinculada'));
      c.append(button('Editar', () => projectEditor(p)), button(p.archived ? 'Restaurar' : 'Arquivar', async () => { await call('project_save', {...p, archived: !p.archived}); await refresh(); renderProjectsView(); }));
    }
  }
  function renderProjectsView() { content.replaceChildren(); renderProjects(); }
  function projectEditor(p = {}) {
    editing = true;
    content.replaceChildren(); const form = node('form', null, 'workspace-form');
    const name = field(form, 'Nome', 'name', p.name); name.required = true; name.maxLength = 200;
    const folder = field(form, 'Pasta (caminho completo)', 'folder', p.folder);
    const instructions = field(form, 'Instruções do projeto', 'instructions', p.instructions, 'textarea');
    const files = field(form, 'Arquivos de referência (um caminho por linha)', 'files', (p.files || []).join('\n'), 'textarea');
    form.append(node('p', 'Caminhos relativos usam a pasta do projeto. Referências de texto entram no contexto a cada pedido, com trechos e indicação para continuar a leitura. Outros formatos ficam disponíveis pelo caminho.', 'workspace-hint'));
    form.append(button('Escolher referências', async () => { const selected = await window.pywebview.api.escolher_arquivos(); files.value = [...new Set([...files.value.split('\n').filter(Boolean), ...selected])].join('\n'); }));
    formSubmit(form, 'Salvar projeto', async () => { await call('project_save', {id: p.id, name: name.value, folder: folder.value, instructions: instructions.value, files: files.value.split('\n').map(s => s.trim()).filter(Boolean), archived: !!p.archived}); await refresh(); renderProjectsView(); });
    form.append(button('Voltar', renderProjectsView)); content.append(form);
  }
  async function renderLearning() {
    const data = await call('learning_list');
    content.append(node('p', 'Quando você corrige a Verna, e a cada 10 mensagens numa conversa, ela sugere o que aprender. Nada vale sem sua aprovação: fatos viram memórias, preferências entram nas instruções dela e skills viram novos procedimentos.', 'workspace-hint'));
    content.append(node('h3', `Sugestões (${data.pending.length})`));
    if (!data.pending.length) content.append(node('p', 'Nenhuma sugestão pendente.', 'workspace-hint'));
    const kinds = {fact: 'Fato sobre você', preference: 'Preferência', skill: 'Nova skill'};
    for (const s of data.pending) {
      const isSkill = s.kind === 'skill';
      const c = card(isSkill ? `${kinds.skill}: ${s.name}` : (kinds[s.kind] || kinds.preference));
      const form = node('form', null, 'workspace-form');
      const text = field(form, isSkill ? 'Descrição (quando usar)' : 'Texto (pode editar antes de aprovar)', 'text', s.text, 'textarea');
      const body = isSkill ? field(form, 'Passos da skill (pode editar antes de criar)', 'body', s.body || '', 'textarea') : null;
      if (isSkill && s.when && s.when.length) form.append(node('p', 'Gatilhos: ' + s.when.join(', '), 'workspace-hint'));
      if (s.reason) form.append(node('p', 'Motivo: ' + s.reason, 'workspace-hint'));
      form.append(node('p', s.source === 'review' ? 'Origem: revisão periódica da conversa' : 'Sua mensagem: ' + s.source, 'workspace-hint'));
      const label = isSkill ? 'Criar skill' : (s.kind === 'fact' ? 'Salvar na memória' : 'Aprovar preferência');
      formSubmit(form, label, async () => {
        await call('learning_approve', isSkill ? {id: s.id, text: text.value, body: body.value} : {id: s.id, text: text.value});
        toast(isSkill ? 'Skill criada' : 'Aprendido'); await renderCurrent();
      });
      form.append(button('Descartar', async () => { await call('learning_reject', {id: s.id}); await renderCurrent(); }));
      c.append(form); content.append(c);
    }
    content.append(node('h3', `Preferências aprovadas (${data.preferences.length})`));
    for (const p of data.preferences) {
      const c = card(p.text);
      c.append(button('Remover', async () => { await call('learning_remove', {id: p.id}); toast('Preferência removida'); await renderCurrent(); }));
      content.append(c);
    }
  }
  async function renderMemories() {
    const search = node('form', null, 'workspace-form'); const query = field(search, 'Buscar memórias', 'query', memoryQuery);
    formSubmit(search, 'Buscar', async () => { memoryQuery = query.value; memoryOffset = 0; await renderCurrent(); }); content.append(search, button('Adicionar memória', () => memoryEditor()));
    const result = await call('memory_list', {query: memoryQuery, offset: memoryOffset});
    content.append(node('p', `${result.total} memórias · página ${Math.floor(memoryOffset / 30) + 1}`));
    for (const m of result.items) {
      const c = card(m.key); c.append(node('p', m.value), button('Editar', () => memoryEditor(m)), button('Excluir', async () => {
        c.replaceChildren(node('p', 'Excluir esta memória?'), button('Excluir definitivamente', async () => { await call('memory_delete', {key: m.key}); await renderCurrent(); }), button('Voltar', renderCurrent));
      }));
    }
    if (memoryOffset) content.append(button('Anteriores', async () => { memoryOffset -= 30; await renderCurrent(); }));
    if (memoryOffset + 30 < result.total) content.append(button('Próximas', async () => { memoryOffset += 30; await renderCurrent(); }));
  }
  function memoryEditor(m = {}) {
    editing = true;
    content.replaceChildren(); const form = node('form', null, 'workspace-form');
    const key = field(form, 'Nome da memória', 'key', m.key); key.required = true; key.readOnly = !!m.key;
    const value = field(form, 'Fato ou preferência', 'value', m.value, 'textarea'); value.required = true;
    formSubmit(form, 'Salvar memória', async () => { await call('memory_save', {key: key.value, value: value.value}); await renderCurrent(); });
    form.append(button('Voltar', renderCurrent)); content.append(form);
  }
  function renderTasks() {
    content.append(node('p', 'Execuções reais. “Retornou” não confirma o efeito externo. Etapas e pendências declaradas são fornecidas pelo modelo.', 'workspace-hint'));
    if (!state?.tasks.length) content.append(node('p', 'Nenhuma tarefa executada.'));
    const labels = {queued: 'Na fila', running: 'Executando', waiting: 'Aguardando confirmação', completed: 'Concluída', incomplete: 'Incompleta', interrupted: 'Interrompida', error: 'Erro', cancelled: 'Cancelada', resuming: 'Retomada solicitada', resumed: 'Retomada em outra execução'};
    for (const task of state?.tasks || []) {
      const details = node('details', null, 'workspace-card'); details.dataset.id = task.id;
      const ledger = task.ledger || {};
      const suite = ledger.checks?.some(c => c.scope === 'suite' && c.current && c.passed);
      const delivery = [task.response_delivered ? 'Resposta entregue' : '',
        {verified:suite ? 'Testes da suíte passaram' : 'Alterações verificadas', unverified:'Ação não verificada'}[task.verification]].filter(Boolean);
      const status = task.status === 'completed' && delivery.length ? delivery.join(' · ') : (labels[task.status] || task.status);
      details.append(node('summary', `${status} · ${task.objective.slice(0, 120)}`));
      if (task.status !== 'completed' && delivery.length) details.append(node('p', delivery.join(' · '), 'workspace-hint'));
      if (ledger.expected_outputs?.length) {
        details.append(node('p', `${ledger.verified_outputs.length} de ${ledger.expected_outputs.length} saídas conferidas · ${ledger.expected_outputs.join(', ')}`));
      } else if (ledger.files_changed?.length) {
        details.append(node('p', `Arquivos alterados · ${ledger.files_changed.length}`));
      }
      if (ledger.checks?.some(c => c.scope === 'selected')) details.append(node('p', 'Execução de testes selecionados'));
      for (const item of ledger.approvals || []) {
        details.append(node('p', `Permissão · ${item.tool} · ${item.status}`));
      }
      if (task.verification_detail) {
        details.append(node('p', task.verification_detail, 'workspace-hint'));
      }
      details.append(node('p', `Conversa #${task.conversation_id} · ${task.id.slice(0, 8)}`), node('p', task.step || ''));
      if (task.pending?.length) { details.append(node('strong', 'Pendências declaradas')); const ul = node('ul'); task.pending.forEach(p => ul.append(node('li', p))); details.append(ul); }
      for (const event of task.events || []) {
        const e = node('details', null, 'task-event'); e.dataset.id = `${task.id}-${event.at}`;
        e.append(node('summary', `${new Date(event.at * 1000).toLocaleTimeString()} · ${event.kind} · ${event.text.slice(0, 180)}`));
        e.append(node('pre', event.result || JSON.stringify(event.arguments || {}, null, 2))); details.append(e);
      }
      if (task.result) details.append(node('pre', task.result));
      details.append(button('Histórico completo', async () => {
        const full = await call('task_detail', {id: task.id}); editing = true;
        content.replaceChildren(button('Voltar às tarefas', renderCurrent), node('pre', JSON.stringify(full, null, 2)));
      }));
      details.append(button('Abrir conversa', async () => { panel.close(); await selecionarConversa(task.conversation_id); }));
      if (['running', 'queued', 'waiting'].includes(task.status)) details.append(button('Cancelar tarefa', async () => { await call('task_cancel', {id: task.id}); await refresh(); }));
      if (['interrupted', 'incomplete', 'cancelled', 'error'].includes(task.status)) details.append(button('Retomar', async () => { await call('task_resume', {id: task.id}); await refresh(); toast('Retomada adicionada à fila'); }));
      content.append(details);
    }
  }
  function renderRoutines() {
    content.append(node('p', 'Executam com a Verna aberta ou minimizada. Execuções perdidas precisam ser acionadas manualmente.', 'workspace-hint'), button('Nova rotina', () => routineEditor()));
    for (const r of state?.routines || []) {
      const c = card(r.name); c.append(node('p', r.prompt));
      const stateLabel = r.running ? 'Em execução' : r.enabled ? 'Ativa' : 'Pausada';
      if (r.schedule === 'event') {
        const status = state?.trigger_status?.[r.id] || {};
        c.append(node('p', `${stateLabel} · ${triggerSummary(r.trigger || {})}`));
        if (r.last_event) c.append(node('p', 'Último evento: ' + JSON.stringify(r.last_event).slice(0, 200), 'workspace-hint'));
        if (status.error) c.append(node('p', 'Erro no gatilho: ' + status.error, 'workspace-hint'));
        if (status.webhook_url) {
          const code = node('pre', `curl -X POST ${status.webhook_url} -H "X-Verna-Secret: ${r.trigger.secret}" -H "Content-Type: application/json" -d "{\\"texto\\": \\"exemplo\\"}"`, 'workspace-code');
          c.append(node('p', 'Chame este endereço (só neste PC) com o segredo no cabeçalho X-Verna-Secret:', 'workspace-hint'), code);
        }
      } else {
        c.append(node('p', `${stateLabel} · ${r.missed ? 'Execução perdida' : 'Próxima: ' + new Date(r.next_due * 1000).toLocaleString()}`));
      }
      c.append(button('Editar', () => routineEditor(r)), button('Executar uma vez', async () => { await call('routine_run', {id: r.id}); await refresh(); await renderCurrent(); }), button(r.enabled ? 'Pausar' : 'Ativar', async () => { await call('routine', {action: r.enabled ? 'pause' : 'save', id: r.id, enabled: true}); await refresh(); await renderCurrent(); }));
      c.append(button('Excluir', async () => { c.replaceChildren(node('p', 'Excluir esta rotina?'), button('Confirmar exclusão', async () => { await call('routine', {action: 'delete', id: r.id}); await refresh(); await renderCurrent(); }), button('Voltar', renderCurrent)); }));
      if (r.last_conversation) c.append(button('Último resultado', async () => { panel.close(); await selecionarConversa(r.last_conversation); }));
    }
  }
  function triggerSummary(t) {
    const events = {process_started: `quando ${t.process} abrir`, process_stopped: `quando ${t.process} fechar`, usb_inserted: 'quando um pendrive for conectado', battery_low: `bateria abaixo de ${t.threshold}%`, unlocked: 'quando o PC for desbloqueado'};
    if (t.type === 'folder') return `Arquivos ${t.pattern} em ${t.path}`;
    if (t.type === 'gmail') return `Gmail: ${t.query} (a cada ${t.minutes} min)`;
    if (t.type === 'webhook') return 'Chamada local (webhook)';
    if (t.type === 'system') return events[t.event] || t.event;
    return 'Gatilho';
  }
  function routineEditor(r = {}) {
    editing = true;
    content.replaceChildren(); const form = node('form', null, 'workspace-form');
    const name = field(form, 'Nome', 'name', r.name); name.required = true;
    const prompt = field(form, 'O que a Verna deve fazer?', 'prompt', r.prompt, 'textarea'); prompt.required = true;
    const project = select(form, 'Projeto', 'project', projectOptions(), r.project_id || '');
    const schedule = select(form, 'Agenda', 'schedule', [['once', 'Uma vez'], ['interval', 'Intervalo'], ['weekly', 'Semanal'], ['event', 'Quando algo acontecer']], r.schedule || 'weekly');
    const t = r.trigger || {};
    const triggerType = select(form, 'Gatilho', 'trigger_type', [['folder', 'Arquivo novo ou alterado numa pasta'], ['gmail', 'E-mail novo no Gmail'], ['webhook', 'Chamada local (webhook)'], ['system', 'Evento do sistema']], t.type || 'folder');
    const folderPath = field(form, 'Pasta', 'trigger_path', t.path || '');
    const folderPattern = field(form, 'Arquivos (padrão, ex.: *.pdf)', 'trigger_pattern', t.pattern || '*');
    const gmailQuery = field(form, 'Busca do Gmail (ex.: from:chefe is:unread)', 'trigger_query', t.query || '');
    const gmailMinutes = field(form, 'Verificar a cada (minutos)', 'trigger_minutes', t.minutes || 5, 'number'); gmailMinutes.min = 1;
    const systemEvent = select(form, 'Evento', 'trigger_event', [['process_started', 'Programa abriu'], ['process_stopped', 'Programa fechou'], ['usb_inserted', 'Pendrive conectado'], ['battery_low', 'Bateria baixa'], ['unlocked', 'PC desbloqueado']], t.event || 'process_started');
    const processName = field(form, window.vernaPlatform === 'windows' ? 'Programa (ex.: notepad.exe)' : 'Programa (ex.: firefox)', 'trigger_process', t.process || '');
    const threshold = field(form, 'Bateria abaixo de (%)', 'trigger_threshold', t.threshold || 20, 'number');
    const cooldown = field(form, 'Intervalo mínimo entre execuções (segundos)', 'trigger_cooldown', t.cooldown_seconds ?? 60, 'number'); cooldown.min = 0;
    const triggerNote = node('p', 'E-mails e webhooks vêm de outras pessoas: essas execuções sempre pedem confirmação para ações arriscadas, mesmo em YOLO.', 'workspace-hint');
    form.append(triggerNote);
    function triggerPayload() {
      const type = triggerType.value, base = {type, cooldown_seconds: Number(cooldown.value)};
      if (type === 'folder') return {...base, path: folderPath.value, pattern: folderPattern.value};
      if (type === 'gmail') return {...base, query: gmailQuery.value, minutes: Number(gmailMinutes.value)};
      if (type === 'system') return {...base, event: systemEvent.value, process: processName.value, threshold: Number(threshold.value)};
      return base;
    }
    const when = field(form, 'Data e hora (execução única)', 'when', r.when || '', 'datetime-local');
    const minutes = field(form, 'Intervalo em minutos', 'minutes', r.minutes || 60, 'number'); minutes.min = 1;
    const clock = field(form, 'Horário semanal', 'clock', r.clock || '09:00', 'time');
    const days = node('fieldset', null, 'weekday-picker'); days.append(node('legend', 'Dias da semana'));
    const dayInputs = ['Segunda', 'Terça', 'Quarta', 'Quinta', 'Sexta', 'Sábado', 'Domingo'].map((label, index) => {
      const wrap = node('label'), checkbox = node('input'); checkbox.type = 'checkbox'; checkbox.value = index;
      checkbox.checked = (r.weekdays || [4]).includes(index); wrap.append(checkbox, document.createTextNode(label)); days.append(wrap); return checkbox;
    });
    form.append(days);
    const zone = field(form, 'Fuso horário', 'timezone', r.timezone || 'America/Cuiaba');
    function visibility() {
      const s = schedule.value, ev = s === 'event', type = triggerType.value, sys = systemEvent.value;
      when.parentElement.hidden = s !== 'once'; minutes.parentElement.hidden = s !== 'interval'; clock.parentElement.hidden = days.hidden = s !== 'weekly';
      zone.parentElement.hidden = ev;
      triggerType.parentElement.hidden = cooldown.parentElement.hidden = !ev;
      folderPath.parentElement.hidden = folderPattern.parentElement.hidden = !ev || type !== 'folder';
      gmailQuery.parentElement.hidden = gmailMinutes.parentElement.hidden = !ev || type !== 'gmail';
      systemEvent.parentElement.hidden = !ev || type !== 'system';
      processName.parentElement.hidden = !ev || type !== 'system' || !['process_started', 'process_stopped'].includes(sys);
      threshold.parentElement.hidden = !ev || type !== 'system' || sys !== 'battery_low';
      triggerNote.hidden = !ev || !['gmail', 'webhook'].includes(type);
    }
    for (const control of [schedule, triggerType, systemEvent]) control.addEventListener('change', visibility);
    visibility();
    formSubmit(form, 'Salvar rotina', async () => {
      const payload = {action: 'save', id: r.id, name: name.value, prompt: prompt.value, project_id: project.value, schedule: schedule.value, when: when.value, minutes: Number(minutes.value), clock: clock.value, weekdays: dayInputs.filter(c => c.checked).map(c => Number(c.value)), timezone: zone.value, enabled: r.enabled ?? true};
      if (schedule.value === 'event') payload.trigger = triggerPayload();
      await call('routine', payload); await refresh(); await renderCurrent();
    });
    form.append(button('Voltar', renderCurrent)); content.append(form);
  }
  function renderArtifacts() {
    if (!state?.artifacts.length) content.append(node('p', 'Os arquivos encontrados nos resultados das ferramentas aparecerão aqui.'));
    for (const file of state?.artifacts || []) {
      const c = card(file.name); c.append(node('p', file.path), button('Prévia', async () => { await preview(file); panel.close(); }), button('Abrir', () => call('artifact_open', {id: file.id})), button('Mostrar na pasta', () => call('artifact_folder', {id: file.id})), button('Copiar caminho', () => copy(file.path)));
    }
  }
  async function preview(file, page = 0) {
    const cid = conversaAtivaId, ticket = ++previewVersion;
    const target = el('previewContent'); target.replaceChildren(node('p', 'Carregando arquivo…'));
    window.vernaContext?.open('file');
    let result;
    try { result = await call('artifact_preview', {id: file.id, page}); }
    catch (e) { if (ticket === previewVersion && cid === conversaAtivaId) target.replaceChildren(node('p', e.message, 'activity-error')); return; }
    if (ticket !== previewVersion || cid !== conversaAtivaId) return;
    target.replaceChildren();
    el('previewTitle').textContent = file.name;
    target.append(node('p', `${result.name || file.name} · ${result.extension || result.type} · ${result.size == null ? 'Tamanho indisponível' : new Intl.NumberFormat('pt-BR').format(result.size) + ' bytes'}`, 'workspace-hint'));
    const tools = node('div', null, 'file-actions');
    tools.append(button('Copiar caminho', () => copy(result.path || file.path)), button('Abrir', async () => {
      if (confirm('Abrir este arquivo no aplicativo padrão do sistema?')) await call('artifact_open', {id: file.id});
    })); target.append(tools);
    if (result.type === 'image') { const img = node('img'); img.src = result.url; img.alt = file.name; target.append(img); }
    else if (result.type === 'html') {
      const frame = node('iframe'); frame.setAttribute('sandbox', ''); frame.title = file.name;
      frame.srcdoc = '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; img-src data:; font-src data:;">' + result.text; target.append(frame);
    } else if (result.type === 'pdf') {
      const nav = node('div'); nav.append(node('p', `Página ${result.page + 1} de ${result.pages}`));
      if (result.page > 0) nav.append(button('Página anterior', () => preview(file, result.page - 1)));
      if (result.page + 1 < result.pages) nav.append(button('Próxima página', () => preview(file, result.page + 1)));
      const img = node('img'); img.src = result.url; img.alt = `${file.name} · página ${result.page + 1}`; target.append(nav, img);
    }
    else if (result.type === 'csv') {
      if (result.truncated) target.append(node('p', 'Prévia parcial: até 200 linhas e 40 colunas.', 'workspace-hint'));
      const table = node('table');
      for (const row of result.rows) { const tr = node('tr'); for (const value of row) tr.append(node('td', value)); table.append(tr); }
      const wrap = node('div', null, 'csv-preview'); wrap.append(table); target.append(wrap);
    } else {
      const pre = node('pre'), code = node('code', result.text);
      if (result.language) code.className = `language-${result.language}`;
      pre.append(code); target.append(pre);
      if (result.language && window.hljs) hljs.highlightElement(code);
      if (result.truncated) target.append(node('p', 'Prévia parcial: conteúdo limitado para manter a interface responsiva.', 'workspace-hint'));
    }
    el('resultPreview').hidden = false; document.body.classList.add('preview-open');
  }
  let previewVersion = 0;
  let previewConversation = conversaAtivaId;
  window.addEventListener('verna:conversation', () => { if (previewConversation !== conversaAtivaId) previewVersion++; previewConversation = conversaAtivaId; });
  async function renderHandsFree() {
    const box = node('form', null, 'workspace-form');
    const everywhere = window.vernaPlatform === 'windows' ? 'em qualquer lugar do Windows' : 'em qualquer lugar da área de trabalho';
    box.append(node('h3', 'Mãos livres'), node('p', 'Diga "Verna" (ou "Verna, …" com o pedido) ou aperte Ctrl+Alt+V ' + everywhere + '. A resposta é falada enquanto é gerada; depois, alguns segundos para continuar sem repetir "Verna". Tudo roda localmente. O microfone só fica ligado com a opção abaixo ativa.', 'workspace-hint'));
    let state;
    try { state = await window.pywebview.api.configurar_voz_maos_livres(); }
    catch (error) { box.append(node('p', 'Voz mãos livres indisponível: ' + (error.message || error))); content.append(box); return; }
    const toggle = (label, checked) => { const wrap = node('label'), input = node('input'); input.type = 'checkbox'; input.checked = checked; wrap.append(input, document.createTextNode(' ' + label)); box.append(wrap); return input; };
    const wake = toggle('Ouvir a palavra "Verna" (microfone sempre ligado)', state.wake_word);
    const hotkey = toggle('Atalho Ctrl+Alt+V para falar ou interromper', state.hotkey);
    if (state.hotkey_note) box.append(node('p', state.hotkey_note, 'workspace-hint'));
    const voice = select(box, 'Voz neural (Piper)', 'piper_voice', state.voices.map(v => [v.value, v.label + (v.installed ? '' : ' · baixa ~60 MB')]), state.piper_voice);
    const apply = async (extra = {}) => {
      try { state = await window.pywebview.api.configurar_voz_maos_livres(wake.checked, hotkey.checked, ...(extra.voice ? [extra.voice] : [])); toast('Voz mãos livres atualizada'); }
      catch (error) { toast('Não foi possível aplicar: ' + (error.message || error)); }
    };
    wake.addEventListener('change', () => apply());
    hotkey.addEventListener('change', () => apply());
    box.append(button('Usar e testar esta voz', async () => { toast('Preparando a voz; o primeiro uso baixa o modelo.'); await apply({voice: voice.value}); await call('speak_piper', {text: 'Oi! Eu sou a Verna. Pode falar comigo quando quiser.'}); }));
    content.append(box);
  }
  async function renderVoice() {
    await renderHandsFree();
    content.append(node('p', 'Transcrição local em português ou inglês. A voz de leitura prefere inglês; o idioma das respostas permanece o da conversa.', 'workspace-hint'));
    content.append(button('Preparar / baixar modelo de transcrição', async () => { toast('Preparando modelo local small; o primeiro download pode demorar.'); await call('voice_prepare'); toast('Modelo pronto'); }));
    const info = await call('voice_list');
    const form = node('form', null, 'workspace-form');
    if (!info.voices.length) { content.append(node('p', window.vernaPlatform === 'windows' ? 'Nenhuma voz instalada. No Windows, abra Configurações → Hora e idioma → Fala.' : 'Nenhuma voz disponível.')); return; }
    const voices = [...info.voices].sort((a, b) => (a.language === 'en-US' ? 0 : a.language.startsWith('en') ? 1 : 2) - (b.language === 'en-US' ? 0 : b.language.startsWith('en') ? 1 : 2));
    const voice = select(form, 'Voz para leitura', 'voice', voices.map(v => [v.name, v.label ? v.label + (v.installed === false ? ' · baixa ~60 MB' : '') : `${v.name} · ${v.language}`]), info.selected?.name || voices[0].name);
    formSubmit(form, 'Usar esta voz', async () => { await call('voice_select', {name: voice.value}); toast('Voz selecionada'); });
    form.append(button('Testar voz', async () => { await call('voice_select', {name: voice.value}); await speak('Hello! I am Verna. I am ready to help.'); }), button('Parar voz', stopSpeech)); content.append(form);
  }
  async function copy(text) {
    const focused = document.activeElement;
    try { await navigator.clipboard.writeText(String(text)); }
    catch (_) {
      const area = node('textarea'); area.value = text; area.className = 'clipboard-fallback'; document.body.append(area); area.select();
      let ok = false;
      try { ok = document.execCommand('copy'); } finally { area.remove(); focused?.focus(); }
      if (!ok) { toast('Não foi possível copiar. Selecione o texto e use Ctrl+C.', {type:'error'}); return false; }
    }
    toast('Copiado', {type:'success'}); return true;
  }
  async function speak(text) { try { await call('speak', {text: String(text).replace(/```[\s\S]*?```/g, ' Code block. ').replace(/[*#`]/g, '')}); } catch (e) { toast(e.message, {type:'error'}); } }
  async function stopSpeech() { try { await call('speech_stop'); } catch(e) { toast(e.message, {type:'error'}); } }
  async function receiveFiles(files) {
    if (input.disabled) return;
    for (const file of files) {
      const key=`${file.name}:${file.size}:${file.lastModified}`;
      if(anexosSelecionados.some(a=>a.clientKey===key)){toast('Este arquivo já está anexado.',{type:'info'});continue;}
      if (file.size > 25 * 1024 * 1024) { toast('Limite de 25 MB por arquivo'); continue; }
      const base64 = await new Promise((resolve, reject) => { const reader = new FileReader(); reader.onload = () => resolve(String(reader.result).split(',')[1]); reader.onerror = reject; reader.readAsDataURL(file); });
      const saved = await call('attachment', {name: file.name, base64});
      if(window.vernaFiles)vernaFiles.add(saved,key);
      else anexosSelecionados.push({path: saved.path, nome: saved.name});
    }
    renderizarAnexos();
  }
  input.addEventListener('keydown', event => { if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); if (!input.disabled) composer.requestSubmit(); } });
  input.addEventListener('input', () => { input.style.height = 'auto'; input.style.height = Math.min(input.scrollHeight, 180) + 'px'; });
  input.addEventListener('paste', event => { const files = [...event.clipboardData.files]; if (files.length) { event.preventDefault(); receiveFiles(files).catch(e => toast(e.message, {type:'error'})); } });
  const chat = document.querySelector('.chat');
  chat.addEventListener('dragover', e => { if (e.dataTransfer.types.includes('Files')) { e.preventDefault(); chat.classList.add('drag-files'); } });
  chat.addEventListener('dragleave', e => { if (!chat.contains(e.relatedTarget)) chat.classList.remove('drag-files'); });
  chat.addEventListener('drop', e => { e.preventDefault(); chat.classList.remove('drag-files'); receiveFiles([...e.dataTransfer.files]).catch(err => toast(err.message, {type:'error'})); });
  el('screenBtn').addEventListener('click', async () => {
    if (input.disabled) return;
    el('screenBtn').disabled = true;
    el('screenBtn').setAttribute('aria-busy', 'true');
    try {
      const shot = await call('screen');
      content.replaceChildren(); el('workspaceTitle').textContent = 'Captura de tela'; view = 'screen'; error();
      const image = node('img', null, 'screen-preview'); image.src = shot.preview; image.alt = 'Prévia da captura';
      content.append(image, button('Anexar à pergunta', () => { if(window.vernaFiles)vernaFiles.add(shot);else anexosSelecionados.push({path: shot.path, nome: shot.name}); renderizarAnexos(); panel.close(); }), button('Descartar', () => panel.close()));
      if (!panel.open) panel.showModal();
    } catch (e) { toast(e.message, {type:'error'}); }
    finally { el('screenBtn').disabled = false; el('screenBtn').setAttribute('aria-busy', 'false'); }
  });
  async function stopRecording() {
    recording = false; clearTimeout(recordTimer); const btn = el('voiceBtn'); window.vernaIcons.setButton(btn, 'loader', 'Transcrevendo…', true); btn.disabled = true;
        btn.setAttribute('aria-busy', 'true');
    try { const answer = await call('voice_stop'); input.value = [input.value, answer.text].filter(Boolean).join(' '); input.dispatchEvent(new Event('input')); input.focus(); toast('Transcrição pronta para revisar e enviar'); }
    catch (e) { toast(e.message, {type:'error'}); } finally { btn.disabled = false; window.vernaIcons.setButton(btn, 'mic', 'Gravar mensagem', true); btn.classList.remove('recording'); btn.setAttribute('aria-busy', 'false'); }
  }
  el('voiceBtn').addEventListener('click', async () => {
    if (recording) return stopRecording();
    if (input.disabled) return;
    try { await call('voice_start'); recording = true; window.vernaIcons.setButton(el('voiceBtn'), 'stop', 'Parar gravação', true); el('voiceBtn').classList.add('recording'); recordTimer = setTimeout(stopRecording, 120000); }
    catch (e) { toast(e.message, {type:'error'}); }
  });
  document.querySelectorAll('[data-workspace]').forEach(b => b.addEventListener('click', () => open(b.dataset.workspace).catch(e => toast(e.message, {type:'error'}))));
  el('manageProjects').addEventListener('click', () => open('projects'));
  el('projectFilter').addEventListener('change', () => renderizarConversas(conversasCache));
  el('closeWorkspace').addEventListener('click', () => panel.close());
  el('closePreview').addEventListener('click', () => { el('resultPreview').hidden = true; document.body.classList.remove('preview-open'); });
  window.vernaWorkspace = {call, refresh, copy, speak, stopSpeech, open, receiveFiles, toast, preview,
    get recording() { return recording; },
    lessonSuggested(payload) {
      const notice = toast('A Verna sugere aprender: ' + payload.text, {persistent: true});
      if (!notice.querySelector('.toast-action')) {
        const action = button('Revisar', async () => { await open('learning'); });
        action.classList.add('toast-action'); notice.append(action);
      }
    },
    routineFinished(payload) {
      window.dispatchEvent(new Event('verna:request-finished'));
      const notice = toast(payload.title, {persistent:true});
      if (!notice.querySelector('.toast-action')) {
        const action = button('Abrir resultado', async () => { await selecionarConversa(payload.conversation_id); });
        action.className = 'toast-action'; notice.append(action);
      }
      refresh();
    },
    changed(payload) {
      clearTimeout(refreshTimer);
      refreshTimer = setTimeout(async () => {
        await refresh();
        if (payload.conversation_id === conversaAtivaId && !document.body.classList.contains('busy')) {
          const task = state?.tasks.find(t => t.id === payload.task_id);
          if (task && ['completed', 'incomplete', 'error', 'cancelled'].includes(task.status)) {
            window.dispatchEvent(new Event('verna:request-finished'));
            // This page's own turn was rendered from the send call; reloading would
            // re-run Markdown, highlighting and math for the whole visible history.
            if (task.origin !== 'cli' && typeof ownRenderedRequests !== 'undefined'
                && ownRenderedRequests.has(task.ui_request_id)) return;
            const result = await call('conversation_messages');
            if (result?.conversation_id === conversaAtivaId) carregarMensagens(result.messages, null, result);
          }
        }
      }, 250);
    }
  };
  composer.addEventListener('submit', event => {
    if (recording) { event.preventDefault(); event.stopImmediatePropagation(); toast('Pare a gravação e revise a transcrição antes de enviar.'); }
  }, true);
  setInterval(() => { if (panel.open && !editing && ['tasks', 'artifacts', 'routines'].includes(view)) refresh(); }, 3000);
})();
