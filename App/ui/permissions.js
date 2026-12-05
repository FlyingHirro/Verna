// Global permission level: chat-bar selector and Settings selector stay in sync.
(() => {
  'use strict';
  const selects = () => ['permissionSelect', 'permissionLevelSetting']
    .map(id => document.getElementById(id)).filter(Boolean);

  function render(state) {
    for (const select of selects()) {
      select.replaceChildren(...state.levels.map(item => new Option(item.label, item.value)));
      select.value = state.level;
      select.dataset.level = state.level;
    }
  }

  async function load() {
    try {
      render(await window.pywebview.api.obter_nivel_permissao());
    } catch (error) {
      console.warn('Permission level unavailable', error);
    }
  }

  async function change(event) {
    const select = event.target;
    const previous = select.dataset.level;
    try {
      const result = await window.pywebview.api.definir_nivel_permissao(select.value);
      for (const other of selects()) {
        other.value = result.level;
        other.dataset.level = result.level;
      }
    } catch (error) {
      select.value = previous;  // Saving failed: keep showing the level that is really active.
      console.warn('Could not change permission level', error);
    }
  }

  for (const select of selects()) select.addEventListener('change', change);
  window.addEventListener('pywebviewready', load);

  // Sandbox for autonomous runs (tools/sandbox.py). VERNA_SANDBOX locks it.
  const sandbox = () => document.getElementById('sandboxSetting');

  function renderSandbox(state) {
    const box = sandbox();
    if (!box) return;
    box.checked = Boolean(state.enabled);
    box.disabled = Boolean(state.locked);
    box.title = state.locked ? 'Definido pela variável VERNA_SANDBOX' : '';
    const hint = document.getElementById('sandboxHint');
    if (hint) hint.dataset.confinement = state.confinement || '';
  }

  async function loadSandbox() {
    try {
      renderSandbox(await window.pywebview.api.obter_sandbox());
    } catch (error) {
      console.warn('Sandbox setting unavailable', error);
    }
  }

  async function changeSandbox(event) {
    const box = event.target;
    try {
      renderSandbox(await window.pywebview.api.definir_sandbox(box.checked));
    } catch (error) {
      box.checked = !box.checked;  // Saving failed: show the setting that is really active.
      console.warn('Could not change the sandbox setting', error);
    }
  }

  if (sandbox()) sandbox().addEventListener('change', changeSandbox);
  window.addEventListener('pywebviewready', loadSandbox);
})();
