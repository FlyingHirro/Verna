/* Active skills stay on across messages; each chip shows one and can turn it off.
   While typing, skills whose trigger phrases match the draft are offered too. */
(() => {
  const list = document.getElementById('activeSkills');
  const input = document.getElementById('input');
  if (!list) return;
  let active = [], suggested = [], ticket = 0, draftTicket = 0, timer;

  function button(text, label, className, onclick) {
    const element = document.createElement('button');
    element.type = 'button'; element.className = className; element.textContent = text;
    element.setAttribute('aria-label', label); element.onclick = onclick;
    return element;
  }
  function mentioned(name) {
    return new RegExp(`(^|\\s)@(skill:)?${name.replace(/[-]/g, '\\-')}(?![\\w-])`).test(input?.value || '');
  }
  function render() {
    const offers = suggested.filter(skill => !active.some(item => item.name === skill.name) && !mentioned(skill.name));
    list.replaceChildren(
      ...active.map(skill => {
        const chip = document.createElement('div');
        chip.className = 'skill-chip'; chip.title = skill.description || '';
        const label = document.createElement('span');
        label.className = 'skill-chip-label'; label.textContent = 'Skill ativa · ' + skill.name;
        const off = button('✕', `Desativar skill ${skill.name}`, 'skill-chip-off', async () => {
          off.disabled = true;
          try {
            const result = await window.pywebview.api.desativar_skill(skill.name);
            if (!result.ok) window.vernaWorkspace?.toast(result.error, {type: 'error'});
            active = result.active || []; render();
          } catch (error) {
            window.vernaWorkspace?.toast(String(error.message || error), {type: 'error'});
            off.disabled = false;
          }
        });
        chip.append(label, off);
        return chip;
      }),
      ...offers.map(skill => {
        const chip = document.createElement('div');
        chip.className = 'skill-chip skill-chip-suggestion';
        chip.title = `${skill.description}\nCorresponde a: ${skill.matched.join(', ')}`;
        const label = document.createElement('span');
        label.className = 'skill-chip-label'; label.textContent = 'Sugestão · ' + skill.name;
        const use = button('Ativar', `Ativar skill ${skill.name} nesta mensagem`, 'skill-chip-use', () => {
          // Same path as typing @name: the skill activates when the message is sent.
          input.value = `@${skill.name} ` + input.value.replace(/^\s+/, '');
          input.dispatchEvent(new Event('input', {bubbles: true}));
          input.focus();
        });
        chip.append(label, use);
        return chip;
      }));
    list.hidden = list.childElementCount === 0;
  }
  async function refresh() {
    const current = ++ticket;
    try {
      const skills = await window.pywebview?.api?.listar_skills_ativas?.();
      if (current === ticket && Array.isArray(skills)) { active = skills; render(); }
    } catch { /* Keep the last known chips; the next message refreshes them. */ }
  }
  async function suggest() {
    const current = ++draftTicket, text = input.value;
    if (text.trim().length < 8 || text.trimStart().startsWith('/')) { suggested = []; render(); return; }
    try {
      const skills = await window.pywebview?.api?.sugerir_skills?.(text);
      if (current === draftTicket && Array.isArray(skills)) { suggested = skills; render(); }
    } catch { /* Suggestions are optional. */ }
  }
  input?.addEventListener('input', () => {
    clearTimeout(timer);
    if (!input.value.trim()) { draftTicket++; suggested = []; render(); return; }
    render();  // Hide an offer as soon as its @name is typed.
    timer = setTimeout(suggest, 350);
  });
  window.addEventListener('verna:message', event => {
    if (event.detail?.role === 'user') { clearTimeout(timer); draftTicket++; suggested = []; render(); }
    else refresh();
  });
  window.addEventListener('verna:conversation', refresh);
  window.addEventListener('pywebviewready', refresh);
  window.vernaSkills = {refresh};
})();
