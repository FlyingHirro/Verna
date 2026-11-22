// Answer time limits: shown in minutes, saved in seconds, applied to the next model call.
(() => {
  'use strict';
  const el = id => document.getElementById(id);
  const form = el('timeoutsForm');
  if (!form) return;
  const inputs = () => [...form.querySelectorAll('[data-timeout]')];
  const status = el('timeoutsStatus');
  const minutes = seconds => Math.max(1, Math.round(seconds / 60));
  const say = (text, alert = false) => { status.textContent = text; status.setAttribute('role', alert ? 'alert' : 'status'); };

  function render(settings) {
    const locked = [];
    for (const input of inputs()) {
      const item = settings[input.dataset.timeout];
      if (!item) continue;
      input.value = minutes(item.seconds);
      input.disabled = item.source === 'env';
      input.title = item.source === 'env' ? `Definido pela variável ${item.variable}; remova-a para ajustar aqui.`
        : `Padrão: ${minutes(item.default)} min`;
      if (input.disabled) locked.push(item.variable);
    }
    return locked;
  }

  async function load() {
    if (!window.pywebview?.api?.obter_prazos) return;
    try {
      const locked = render(await window.pywebview.api.obter_prazos());
      say(locked.length ? `Fixados por variável de ambiente: ${locked.join(', ')}.` : '');
    } catch (error) { say('Não foi possível carregar os prazos. ' + String(error), true); }
  }

  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    const values = Object.fromEntries(inputs().filter(input => !input.disabled)
      .map(input => [input.dataset.timeout, Number(input.value) * 60]));
    el('timeoutsSave').disabled = true;
    try {
      const result = await window.pywebview.api.salvar_prazos(values);
      if (!result.ok) throw new Error(result.error);
      render(result.timeouts);
      const task = result.timeouts.task.seconds;
      const capped = ['chat', 'autonomous', 'tool_creation'].some(key => result.timeouts[key].seconds > task);
      say(capped ? 'Prazos salvos. Algum prazo de chamada passa do prazo da tarefa e fica limitado por ele.' : 'Prazos salvos. Valem na próxima chamada ao modelo.');
    } catch (error) { say(String(error), true); }
    finally { el('timeoutsSave').disabled = false; }
  });
  el('timeoutsReload').onclick = load;
  window.addEventListener('pywebviewready', load);
  window.addEventListener('verna:settings', load);
})();
