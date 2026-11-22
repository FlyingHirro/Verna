/* Tools and workflows stay in the ordinary draft/history as @name tokens. */
(() => {
  const input = document.getElementById('input');
  const popup = document.createElement('div');
  popup.id = 'toolMentions'; popup.className = 'tool-mentions'; popup.hidden = true;
  popup.setAttribute('role', 'listbox'); popup.setAttribute('aria-label', 'Skills, ferramentas e anexos');
  document.querySelector('.composer-wrap').append(popup);
  input.setAttribute('aria-controls', popup.id); input.setAttribute('aria-autocomplete', 'list');
  let catalog = null, loading = null, items = [], active = 0, sequence = 0;
  const normalized = text => text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  function token() {
    if (input.selectionStart !== input.selectionEnd) return null;
    const caret = input.selectionStart;
    const match = /(?:^|\s)@([\w-]*)$/.exec(input.value.slice(0, caret));
    if (!match) return null;
    return {query: match[1], start: caret - match[1].length - 1,
      end: caret + (/^[\w-]*/.exec(input.value.slice(caret))[0].length)};
  }
  function close() {
    sequence++; popup.hidden = true; input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant');
  }
  function select(index) {
    if (!items.length) { active = 0; input.removeAttribute('aria-activedescendant'); return; }
    active = (index + items.length) % items.length;
    popup.querySelectorAll('[role="option"]').forEach((row, i) => row.setAttribute('aria-selected', String(i === active)));
    const row = popup.querySelectorAll('[role="option"]')[active];
    if (row) { input.setAttribute('aria-activedescendant', row.id); row.scrollIntoView({block:'nearest'}); }
  }
  function choose(item) {
    const current = token();
    if (!current) return close();
    if (item.attach && document.getElementById('attachBtn').disabled) return;
    input.setRangeText(item.attach ? '' : '@' + (item.token || item.name) + ' ', current.start, current.end, 'end');
    close(); input.dispatchEvent(new Event('input', {bubbles:true})); input.focus();
    if (item.attach) document.getElementById('attachBtn').click();
  }
  function render(current, error = false) {
    const query = normalized(current.query);
    items = [];
    if (!query || normalized('Anexar arquivos files upload').includes(query)) items.push({attach:true, name:'Anexar arquivos', description:'Escolher arquivos do computador'});
    items.push(...(catalog || []).filter(tool => normalized(tool.name + ' ' + tool.description).includes(query)));
    popup.replaceChildren();
    let group = '';
    for (const [index, item] of items.entries()) {
      const label = item.attach ? 'Adicionar' : item.skill ? 'Skills' : 'Ferramentas';
      if (label !== group) {
        const heading = document.createElement('div'); heading.className = 'mention-heading'; heading.textContent = group = label;
        popup.append(heading);
      }
      const row = document.createElement('button'); row.type = 'button'; row.tabIndex = -1;
      row.id = 'mention-option-' + index; row.className = 'mention-option'; row.setAttribute('role', 'option');
      const icon = document.createElement('span'); icon.className = 'mention-icon';
      if (item.attach) icon.append(vernaIcons.create('paperclip')); else icon.textContent = '@';
      const title = document.createElement('strong'); title.textContent = item.name;
      const description = document.createElement('span'); description.textContent = item.description;
      row.append(icon, title, description);
      row.addEventListener('mousedown', event => event.preventDefault());
      row.addEventListener('click', () => choose(item));
      popup.append(row);
    }
    if (!items.length || error) {
      const notice = document.createElement('div'); notice.className = 'mention-heading';
      notice.textContent = error ? 'Não foi possível carregar todas as skills e ferramentas. Digite novamente para tentar.' : catalog === null ? 'Carregando skills e ferramentas…' : 'Nenhuma skill ou ferramenta encontrada';
      popup.append(notice);
    }
    popup.hidden = false; input.setAttribute('aria-expanded', 'true');
    select(0);
  }
  async function update() {
    const current = token();
    if (!current || input.disabled) return close();
    const wasOpen = !popup.hidden;
    const ticket = ++sequence;
    render(current);
    if ((catalog !== null && wasOpen) || !window.pywebview?.api?.listar_ferramentas) return;
    try {
      loading ||= Promise.allSettled([window.pywebview.api.listar_ferramentas(),
        window.pywebview.api.listar_skills?.() ?? {skills:[], errors:[]}]);
      const [tools, workflows] = await loading;
      const valid = list => (Array.isArray(list) ? list : []).filter(t => typeof t.name === 'string' && typeof t.description === 'string');
      const toolList = valid(tools.status === 'fulfilled' ? tools.value : []);
      const skillData = workflows.status === 'fulfilled' ? workflows.value : {skills:[]};
      const skillList = valid(skillData.skills);
      catalog = [...skillList.map(s => ({...s, skill:true,
        token:toolList.some(t => t.name === s.name) ? 'skill:' + s.name : s.name})), ...toolList];
      if (ticket === sequence && token()) render(token(), tools.status === 'rejected' || workflows.status === 'rejected' || skillData.errors?.length);
    } catch { if (ticket === sequence && token()) render(token(), true); }
    finally { loading = null; }
  }
  input.addEventListener('input', update);
  input.addEventListener('click', update);
  input.addEventListener('keyup', event => { if (['ArrowLeft','ArrowRight','Home','End'].includes(event.key)) update(); });
  input.addEventListener('keydown', event => {
    if (popup.hidden || event.isComposing) return;
    if (['ArrowDown','ArrowUp','Escape','Tab'].includes(event.key) || (event.key === 'Enter' && !event.shiftKey)) {
      if (event.key === 'Tab' && !items.length) return close();
      event.preventDefault(); event.stopImmediatePropagation();
      if (event.key === 'Escape') close();
      else if (event.key === 'ArrowDown' && items.length) select(active + 1);
      else if (event.key === 'ArrowUp' && items.length) select(active - 1);
      else if (items.length) choose(items[active]);
    }
  }, true);
  document.addEventListener('pointerdown', event => { if (event.target !== input && !popup.contains(event.target)) close(); });
  window.addEventListener('verna:conversation', close);
  window.addEventListener('pywebviewready', () => { if (token()) update(); });
  document.getElementById('composer').addEventListener('submit', close, true);
})();
