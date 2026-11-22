(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const node = (tag, text, cls) => {
    const element = document.createElement(tag);
    if (text != null) element.textContent = text;
    if (cls) element.className = cls;
    return element;
  };
  function button(label, callback, cls = 'text-button') {
    const item = node('button', label, cls);
    item.type = 'button';
    item.onclick = async () => {
      item.disabled = true;
      try { await callback(); } catch (error) { api.notice(error.message); }
      finally { item.disabled = false; }
    };
    return item;
  }

  let api, pane = 'tasks', generation = 0, detailVersion = 0, openTask = null, openReminder = null;
  const work = (action, values = {}) => api.request('/v2/workspace', {action, ...values});
  const task = (action, args = {}) => api.request('/v2/tasks', {action, ...args});
  const files = (action, cid, args = {}) => api.request('/v2/files', {action, conversation_id: cid, ...args});
  const manage = (action, values) => work(action, {values});
  const date = value => value == null ? '' : new Date(value * 1000).toLocaleString('pt-BR');

  function card(title, text) {
    const item = node('article', null, 'card workspace-card');
    item.append(node('h3', title));
    if (text) item.append(node('p', text, 'subtle'));
    return item;
  }
  function detail(title) {
    $('detailTitle').textContent = title;
    $('detailContent').replaceChildren();
    if (!$('detailSheet').open) $('detailSheet').showModal();
    return $('detailContent');
  }
  function form(title, fields, submit) {
    openTask = null;
    const target = detail(title);
    const editor = node('form');
    const inputs = fields.map(([name, label, type, value]) => {
      const wrapper = node('label', label);
      const field = node(type === 'textarea' ? 'textarea' : Array.isArray(type) ? 'select' : 'input');
      if (Array.isArray(type)) for (const [id, title] of type) field.add(new Option(title, id));
      else if (type !== 'textarea') field.type = type;
      if (type === 'checkbox') field.checked = !!value;
      else field.value = value ?? '';
      wrapper.append(field);
      editor.append(wrapper);
      return [name, field];
    });
    editor.append(button('Salvar', async () => {
      const values = Object.fromEntries(inputs.map(([name, field]) => [name, field.type === 'checkbox' ? field.checked : field.value]));
      await submit(values);
      $('detailSheet').close();
      await render();
    }, 'primary wide'));
    editor.onsubmit = event => event.preventDefault();
    target.append(editor);
  }

  function attachmentCard(meta) {
    const item = card(meta.name, meta.reason);
    if (meta.thumbnail?.startsWith('data:image/png;base64,')) {
      const image = node('img', null, 'preview-image');
      image.src = meta.thumbnail;
      image.alt = meta.name;
      item.append(image);
    }
    if (meta.text_preview) item.append(node('pre', meta.text_preview));
    return item;
  }
  async function showFile(cid, file, page = 0) {
    const version = ++detailVersion;
    openTask = null;
    const target = detail(file.name);
    target.append(button('Salvar no Android', async () => {
      const result = await api.native('saveFile', cid, file.id, file.name);
      if (result.saved) api.notice('Arquivo salvo.');
    }));
    try {
      const preview = await files('preview', cid, {id: file.id, page});
      if (version !== detailVersion || !$('detailSheet').open) return;
      if ((preview.type === 'image' || preview.type === 'pdf') && preview.url?.startsWith('data:image/png;base64,')) {
        const image = node('img', null, 'preview-image');
        image.src = preview.url;
        image.alt = file.name;
        target.append(image);
      } else if (preview.type === 'csv') {
        const table = node('table', null, 'result-table');
        for (const row of preview.rows) {
          const cells = table.insertRow();
          for (const value of row) cells.insertCell().textContent = value;
        }
        target.append(table);
      } else target.append(node('pre', preview.text || 'Prévia indisponível.'));
      if (preview.truncated) target.append(node('p', 'Prévia parcial. Salve o arquivo para ver o conteúdo completo.'));
      if (preview.page > 0) target.append(button('Página anterior', () => showFile(cid, file, page - 1)));
      if (preview.page + 1 < preview.pages) target.append(button('Próxima página', () => showFile(cid, file, page + 1)));
    } catch (error) {
      if (version === detailVersion) target.append(node('p', error.message));
    }
  }
  async function showTask(id) {
    const version = ++detailVersion;
    openTask = id;
    const result = await task('detail', {id});
    if (version !== detailVersion) return;
    const {conversation_id: cid, status, context} = result;
    const target = detail(result.objective);
    target.append(node('p', api.statuses[status] || status));
    target.append(button('Abrir conversa', async () => { $('detailSheet').close(); await api.selectChat(cid); }));
    if (['queued', 'running', 'waiting', 'resuming'].includes(status)) {
      target.append(button('Interromper', async () => { await task('cancel', {id, conversation_id: cid}); await showTask(id); }));
    } else if (['incomplete', 'cancelled', 'interrupted', 'error'].includes(status)) {
      target.append(button('Retomar', async () => { await task('resume', {id, conversation_id: cid}); $('detailSheet').close(); await api.selectChat(cid); }));
    }
    if (result.result) target.append(node('pre', result.result));
    function drawContext(value) {
      if (value.plan) {
        const plan = card('Plano', value.plan.explanation);
        const steps = node('ol');
        for (const step of value.plan.steps) steps.append(node('li', (api.statuses[step.status] || step.status) + ' · ' + step.step));
        plan.append(steps);
        target.append(plan);
      }
      if (value.changes?.length) {
        const changes = card('Alterações');
        for (const row of value.changes) {
          changes.append(node('p', [row.action, row.path, row.status, row.preview ? 'Prévia' : ''].filter(Boolean).join(' · ')));
          if (row.diff) changes.append(node('pre', row.diff));
          if (row.diff_truncated) changes.append(node('p', 'Diferença parcial.'));
        }
        target.append(changes);
      }
      if (value.browsers?.length) {
        const browser = card('Navegador');
        for (const row of value.browsers) {
          browser.append(node('p', row.closed ? 'Sessão encerrada' : row.title || row.url || row.session));
          for (const tab of row.tabs || []) browser.append(node('p', (tab.active ? 'Aba ativa · ' : '') + (tab.url || '')));
        }
        target.append(browser);
      }
      if (value.next_before != null) {
        const older = button('Atividade anterior', async () => {
          const page = await task('detail', {id, before: value.next_before});
          if (openTask !== id) return;
          older.remove();
          drawContext(page.context);
        });
        target.append(older);
      }
    }
    for (const entry of result.events) {
      const event = node('details');
      event.append(node('summary', [entry.text || entry.kind, entry.status].filter(Boolean).join(' · ')));
      if (entry.arguments && entry.arguments !== 'null') event.append(node('pre', entry.arguments));
      if (entry.result && entry.result !== 'null') event.append(node('pre', entry.result));
      target.append(event);
    }
    for (const file of result.files) target.append(button(file.name, () => showFile(cid, file)));
    drawContext(context);
  }

  function editProject(project = {}) {
    form(project.id ? 'Editar projeto' : 'Novo projeto', [
      ['name', 'Nome', 'text', project.name], ['instructions', 'Instruções', 'textarea', project.instructions],
      ['archived', 'Arquivado', 'checkbox', project.archived],
    ], values => work('project_save', {...values, id: project.id}));
  }
  function editMemory(memory = {}) {
    form('Memória', [['key', 'Chave', 'text', memory.key], ['value', 'Conteúdo', 'textarea', memory.value]], values => manage('memory_save', values));
  }
  function editReminder(item = {}) {
    form(item.id ? 'Agendar lembrete' : 'Novo lembrete', [
      ...(!item.id ? [['texto', 'Lembrete', 'textarea', '']] : []),
      ['quando', 'Data e hora no fuso do PC', 'datetime-local', item.scheduled_for?.slice(0, 16)],
      ['repetir_minutos', 'Repetir a cada (minutos, 0 para uma vez)', 'number', (item.repeat_seconds || 0) / 60],
    ], values => work('reminder', {...values, id: item.id, acao: item.id ? 'agendar' : 'adicionar', repetir_minutos: Number(values.repetir_minutos)}));
  }
  async function editRoutine(item = {}) {
    const {items} = await work('projects');
    form(item.id ? 'Editar rotina' : 'Nova rotina', [
      ['name', 'Nome', 'text', item.name], ['prompt', 'Tarefa', 'textarea', item.prompt],
      ['project_id', 'Projeto', [['', 'Sem projeto'], ...items.map(p => [p.id, p.name])], item.project_id],
      ['schedule', 'Agenda', [['once', 'Uma vez'], ['interval', 'Intervalo'], ['weekly', 'Semanal']], item.schedule || 'once'],
      ['when', 'Data e hora para execução única', 'datetime-local', item.when?.slice(0, 16)],
      ['minutes', 'Intervalo em minutos', 'number', item.minutes || 60],
      ['weekdays', 'Dias da semana (seg = 0, dom = 6, separados por vírgula)', 'text', (item.weekdays || [4]).join(',')],
      ['clock', 'Hora da execução semanal', 'time', item.clock || '09:00'],
      ['enabled', 'Ativa', 'checkbox', item.enabled !== false],
    ], values => manage('routine', {...values, id: item.id, action: 'save', minutes: Number(values.minutes),
      weekdays: values.weekdays.split(',').map(value => Number(value.trim()))}));
  }
  async function remove(label, operation) {
    if (!window.confirm(label)) return;
    await operation();
    await render();
  }

  async function render() {
    const version = ++generation;
    const target = $('workspaceContent');
    const container = node('div');
    const cid = api.cid();
    const more = $('moreWorkspace');
    const secondary = $('workspaceSheet').querySelector(`[data-pane="${pane}"]`);
    for (const tab of document.querySelectorAll('#workspaceNav [data-pane], #workspaceSheet [data-pane]')) {
      tab.setAttribute('aria-pressed', String(tab.dataset.pane === pane));
    }
    more.firstChild.textContent = (secondary?.dataset.short || secondary?.textContent || 'Mais') + ' ';
    more.classList.toggle('current', !!secondary);
    try {
      if (pane === 'tasks') {
        async function page(offset = 0) {
          const data = await task('list', {offset});
          for (const item of data.items) {
            const row = card(item.objective, api.statuses[item.status] || item.status);
            row.append(button('Ver tarefa', () => showTask(item.id)));
            container.append(row);
          }
          if (data.next_offset != null) {
            const more = button('Mais tarefas', async () => { await page(data.next_offset); more.remove(); });
            container.append(more);
          }
        }
        await page();
      } else if (pane === 'projects') {
        const {items} = await work('projects');
        container.append(button('Novo projeto', () => editProject()));
        const assignment = node('select');
        assignment.setAttribute('aria-label', 'Projeto da conversa');
        assignment.add(new Option('Sem projeto', ''));
        for (const item of items) assignment.add(new Option(item.name, item.id));
        if (cid) {
          const current = await api.request('/v2/conversations', {action: 'get', conversation_id: cid});
          assignment.value = current.project_id || '';
          const row = card('Projeto da conversa aberta');
          row.append(assignment, button('Atribuir', async () => {
            await work('project_assign', {conversation_id: cid, project_id: assignment.value || null});
            api.notice('Projeto atualizado.');
          }));
          container.append(row);
        }
        for (const item of items) {
          const row = card(item.name, item.archived ? 'Arquivado' : item.instructions);
          row.append(button('Editar', () => editProject(item)));
          container.append(row);
        }
      } else if (pane === 'files' && cid) {
        const {items} = await files('list', cid);
        for (const file of items) container.append(button(file.name, () => showFile(cid, file), 'conversation-item'));
      } else if (pane === 'inbox') {
        const data = await manage('inbox_list', {include_dismissed: true});
        container.append(button('Configurar caixa de entrada', () => form('Caixa de entrada', [
          ['days', 'Dias de histórico', 'number', data.config.days], ['limit', 'Quantidade de itens', 'number', data.config.limit],
        ], values => manage('inbox_config', values))));
        for (const item of data.items) {
          const row = card(item.title, [api.statuses[item.status] || item.status, item.dismissed ? 'Arquivada' : !item.seen ? 'Nova' : ''].filter(Boolean).join(' · '));
          const update = action => manage('inbox_update', {action, task_id: item.task_id, revision: item.revision});
          row.append(button('Ver tarefa', async () => { await update('seen'); await showTask(item.task_id); }),
            button(item.dismissed ? 'Restaurar' : 'Arquivar', async () => { await update(item.dismissed ? 'restore' : 'dismiss'); await render(); }));
          container.append(row);
        }
      } else if (pane === 'reminders') {
        const {items} = await work('reminders');
        container.append(button('Novo lembrete', () => editReminder()));
        for (const item of items) {
          const row = card(item.texto, date(item.due_at));
          if (String(item.id) === openReminder) row.tabIndex = -1;
          row.append(button('Agendar', () => editReminder(item)),
            button('Adiar 10 min', async () => { await work('reminder', {acao: 'adiar', id: item.id, em_segundos: 600}); await render(); }),
            button('Concluir', async () => { await work('reminder', {acao: 'concluir', id: item.id}); await render(); }),
            button('Remover', () => remove('Remover este lembrete?', () => work('reminder', {acao: 'remover', id: item.id}))));
          container.append(row);
        }
      } else if (pane === 'routines') {
        const items = await manage('routine', {action: 'list'});
        container.append(button('Nova rotina', () => editRoutine()));
        for (const item of items) {
          const row = card(item.name, item.enabled ? item.missed ? 'Execução perdida' : date(item.next_due) : 'Pausada');
          row.append(button('Editar', () => editRoutine(item)),
            button('Executar agora', async () => { const result = await manage('routine_run', {id: item.id}); await api.selectChat(result.conversation_id); }),
            button(item.enabled ? 'Pausar' : 'Ativar', async () => {
              await manage('routine', {action: item.enabled ? 'pause' : 'save', enabled: !item.enabled, id: item.id});
              await render();
            }),
            button('Remover', () => remove('Remover esta rotina?', () => manage('routine', {action: 'delete', id: item.id}))));
          container.append(row);
        }
      } else if (pane === 'memory') {
        const query = node('input');
        query.type = 'search';
        query.placeholder = 'Buscar memórias';
        query.setAttribute('aria-label', 'Buscar memórias');
        const results = node('div');
        let serial = 0;
        async function page(offset = 0, ticket = ++serial) {
          const data = await manage('memory_list', {offset, query: query.value});
          if (ticket !== serial) return;
          if (!offset) results.replaceChildren();
          for (const item of data.items) {
            const row = card(item.key, item.value);
            row.append(button('Editar', () => editMemory(item)),
              button('Remover', () => remove('Remover esta memória?', () => manage('memory_delete', {key: item.key}))));
            results.append(row);
          }
          if (offset + 30 < data.total) {
            const more = button('Mais memórias', async () => { await page(offset + 30, ticket); more.remove(); });
            results.append(more);
          }
        }
        query.oninput = () => page().catch(error => api.notice(error.message));
        container.append(query, button('Nova memória', () => editMemory()), results);
        await page();
      }
      if (!container.children.length) container.append(node('p', 'Nenhum item disponível.', 'subtle'));
    } catch (error) { container.replaceChildren(node('p', error.message, 'subtle')); }
    if (version === generation) {
      target.replaceChildren(container);
      target.querySelector('[tabindex="-1"]')?.focus();
      openReminder = null;
    }
  }

  window.mobileWorkspace = {
    init(context) {
      api = context;
      const selectPane = event => {
        const selected = event.target.closest('[data-pane]');
        if (selected) {
          pane = selected.dataset.pane;
          $('workspaceSheet').close();
          render();
        }
      };
      $('workspaceNav').onclick = $('workspaceSheet').onclick = selectPane;
      $('moreWorkspace').onclick = () => $('workspaceSheet').showModal();
      $('refreshWorkspace').onclick = render;
      $('closeDetail').onclick = () => $('detailSheet').close();
      $('detailSheet').addEventListener('close', () => { detailVersion++; openTask = null; });
    },
    button, node, render, showFile, attachmentCard, form,
    changed(ids, visible) {
      if (visible && ['tasks', 'inbox'].includes(pane)) render();
      if (openTask && ids.has(openTask) && $('detailSheet').open) showTask(openTask).catch(error => api.notice(error.message));
    },
    alert(target) {
      const [type, id] = target.split(':', 2);
      if (type === 'tasks') return showTask(id);
      if (type === 'reminders') { pane = 'reminders'; openReminder = id; api.showPage('workspace'); }
    },
  };
})();
