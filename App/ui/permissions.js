// Settings edits the saved level. The chat bar shows the effective level for the next turn.
(() => {
  'use strict';
  const selects = () => ['permissionSelect', 'permissionLevelSetting']
    .map(id => document.getElementById(id)).filter(Boolean);

  const auto = document.getElementById('autonomoSwitch');
  const bar = document.getElementById('permissionSelect');
  const title = bar?.title;
  let saved;

  function showLevel() {
    if (!bar || !saved) return;
    bar.value = saved;
    bar.dataset.level = bar.value;
    bar.disabled = Boolean(auto?.checked && saved === 'read_only');
    bar.title = auto?.checked ? 'Permissão só para esta execução. Sem projeto confiável, a Verna pergunta.' : title;
  }

  function render(state) {
    saved = state.level;
    for (const select of selects()) {
      select.replaceChildren(...state.levels.map(item => new Option(item.label, item.value)));
      select.value = state.level;
      select.dataset.level = state.level;
    }
    showLevel();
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
    if (select === bar && auto?.checked) {
      bar.dataset.level = bar.value;
      return;
    }
    try {
      const result = await window.pywebview.api.definir_nivel_permissao(select.value);
      saved = result.level;
      for (const other of selects()) {
        other.value = result.level;
        other.dataset.level = result.level;
      }
    } catch (error) {
      select.value = saved;
      console.warn('Could not change permission level', error);
    } finally {
      showLevel();
    }
  }

  for (const select of selects()) select.addEventListener('change', change);
  window.takeAutoPermission = () => {
    const level = bar?.value || null;
    showLevel();
    return level;
  };
  auto?.addEventListener('change', showLevel);
  window.addEventListener('pywebviewready', load);
})();
