/* In-app pages and an empty-conversation welcome; generation stays mounted. */
(() => {
  const el = id => document.getElementById(id);
  const view = el('conversationView');
  const settings = el('settingsPage');
  const chat = el('chatScroll');
  const legacy = document.querySelector('.rail-settings');
  // Move existing controls rather than duplicate their IDs or bridge listeners.
  el('workspaceSettings').append(legacy);
  legacy.hidden = false;
  legacy.open = true;
  const appearance = window.vernaAppearance;
  document.querySelector('.skip-link').addEventListener('click', event => { event.preventDefault(); showSettings(false, false); el('input').focus(); });
  const controls = {theme: 'themePreference', font: 'fontPreference', scale: 'scalePreference', width: 'widthPreference'};
  document.querySelectorAll('[data-settings-target]').forEach(button => {
    button.addEventListener('click', () => {
      const title = el(button.dataset.settingsTarget);
      title.closest('.settings-card').scrollIntoView({block:'start', behavior:matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'});
      title.tabIndex = -1; title.focus({preventScroll:true});
    });
  });
  // Jumps land each card below the sticky section nav, whatever height it wraps to.
  // The nav sticks inside the page's top padding, so the offset includes it.
  const jumps = document.querySelector('.settings-jumps');
  const jumpOffset = new ResizeObserver(() => {
    const padding = parseFloat(getComputedStyle(settings).paddingTop) || 0;
    settings.style.setProperty('--settings-jumps-height', `${jumps.offsetHeight + padding}px`);
  });
  jumpOffset.observe(jumps);
  jumpOffset.observe(settings);
  const sectionObserver = new IntersectionObserver(entries => {
    const visible = entries.filter(entry => entry.isIntersecting).sort((a,b) => a.boundingClientRect.top-b.boundingClientRect.top)[0];
    if (!visible) return;
    document.querySelectorAll('[data-settings-target]').forEach(button => {
      if (button.dataset.settingsTarget === visible.target.querySelector('h2').id) button.setAttribute('aria-current','location');
      else button.removeAttribute('aria-current');
    });
  }, {root:settings, rootMargin:'-80px 0px -40% 0px', threshold:0});
  document.querySelectorAll('.settings-card').forEach(card => sectionObserver.observe(card));
  let models = [];
  function describeImatrix(info) {
    if (!info) return 'sem imatrix';
    const source = info.dataset || info.file;
    return `imatrix aplicada na quantização${source ? `: ${source}` : ''}${info.chunks ? ` (${info.chunks} chunks)` : ''}${info.companion ? ` · ${info.companion} está nesta pasta` : ''}`;
  }
  function describeModel() {
    const model = models.find(m => m.path === el('localModelSelect').value);
    el('modelMetadata').textContent = model ? `${model.architecture} · ${model.layers ?? '?'} camadas · contexto máximo ${model.context} · pensamento: ${model.thinking_values?.some(value => value) ? 'detectado no template' : 'não detectado'} · ${describeImatrix(model.imatrix)}` : 'Nenhum GGUF de chat encontrado.';
  }
  async function refreshModels() {
    try {
      const data = await window.pywebview?.api.listar_modelos?.();
      if (!data) return;
      models = data.models;
      el('modelsDirectory').textContent = data.directory || 'Escolha a pasta que contém seus arquivos GGUF.';
      el('openModelsDirectory').disabled = !data.directory;
      el('localModelSelect').replaceChildren(...models.map(m => {
        const option = document.createElement('option'); option.value = m.path;
        option.textContent = m.name + ' · ' + m.path.split(/[\\/]/).pop(); option.selected = m.selected; return option;
      }));
      if (data.errors.length) el('modelStatus').textContent = `${data.errors.length} arquivo(s) não puderam ser lidos. Verifique a pasta e atualize a lista.`;
      describeModel();
    } catch (error) { el('modelStatus').textContent = String(error); }
  }
  el('localModelSelect').onchange = describeModel;
  el('refreshModels').onclick = refreshModels;
  el('chooseModelsDirectory').onclick = async () => {
    try { await window.pywebview?.api.escolher_pasta_modelos?.(); await refreshModels(); }
    catch (error) { el('modelStatus').textContent = String(error); }
  };
  el('openModelsDirectory').onclick = () => window.pywebview?.api.abrir_pasta_modelos?.();
  el('applyModel').onclick = async () => {
    if (!el('localModelSelect').value) return;
    el('applyModel').disabled = true; el('modelStatus').textContent = 'Carregando e verificando o modelo…';
    el('unloadModel').disabled = true;
    try {
      const result = await window.pywebview.api.selecionar_modelo(el('localModelSelect').value);
      if (!result.ok) throw new Error(result.error);
      await inicializarNivelThinking();
      await refreshModels();
      el('modelStatus').textContent = `${result.model} carregado. A escolha foi salva.`;
      window.dispatchEvent(new Event('verna:modelchange'));
    } catch (error) { el('modelStatus').textContent = String(error); }
    finally { el('applyModel').disabled = false; el('unloadModel').disabled = false; }
  };
  el('unloadModel').onclick = async () => {
    el('unloadModel').disabled = el('applyModel').disabled = true;
    el('modelStatus').textContent = 'Descarregando o modelo…';
    try {
      const result = await window.pywebview.api.descarregar_modelo();
      if (!result.ok) throw new Error(result.error);
      el('modelStatus').textContent = 'Modelo descarregado. Será carregado novamente ao enviar uma mensagem ou clicar em Carregar modelo.';
      window.dispatchEvent(new Event('verna:modelchange'));
    } catch (error) { el('modelStatus').textContent = String(error); }
    finally { el('unloadModel').disabled = el('applyModel').disabled = false; }
  };
  function sync() {
    for (const [name, id] of Object.entries(controls)) el(id).value = appearance.preferences[name];
  }
  function status(saved) {
    el('appearanceSaveStatus').textContent = saved
      ? 'Preferências salvas neste dispositivo.'
      : 'Aparência aplicada. O armazenamento está indisponível; as alterações valem apenas nesta sessão.';
  }
  for (const [name, id] of Object.entries(controls)) {
    el(id).addEventListener('change', () => status(appearance.set({[name]: el(id).value})));
  }
  el('resetAppearance').onclick = () => { status(appearance.reset()); sync(); };
  sync();
  let readingTop = 0;
  function showSettings(open, focus = true) {
    if (open && window.vernaIsCompact() && !document.body.classList.contains('sidebar-collapsed')) el('toggleSidebar').click();
    if (open) { refreshModels(); window.dispatchEvent(new Event('verna:settings')); }
    if (open && settings.hidden) readingTop = chat.scrollTop;
    settings.hidden = !open;
    view.hidden = open;
    document.body.classList.toggle('settings-open', open);
    el('chatPageTab').setAttribute('aria-pressed', String(!open));
    el('settingsPageTab').setAttribute('aria-pressed', String(open));
    el('openSettings').setAttribute('aria-pressed', String(open));
    if (!open) chat.scrollTop = readingTop;
    if (focus) (open ? el('settingsTitle') : el('chatPageTab')).focus({preventScroll: true});
    window.dispatchEvent(new Event('verna:layout'));
  }
  el('openSettings').onclick = () => showSettings(true);
  el('settingsPageTab').onclick = () => showSettings(true);
  el('chatPageTab').onclick = () => showSettings(false);
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !settings.hidden && !document.querySelector('dialog:modal')) {
      event.preventDefault(); showSettings(false);
    }
  });
  window.addEventListener('verna:conversation', () => { if (!settings.hidden) showSettings(false, false); });
  window.vernaSettings = {open: () => showSettings(true), close: () => showSettings(false)};

  const welcome = document.createElement('section');
  welcome.id = 'chatWelcome';
  welcome.className = 'chat-welcome';
  welcome.setAttribute('aria-labelledby', 'welcomeTitle');
  welcome.innerHTML = `
    <div class="welcome-emblem" aria-hidden="true"><span class="theme-logo welcome-logo"></span></div>
    <h1 id="welcomeTitle">Fala, Hiro.<br><em>O que é pra hoje?</em></h1>
    <p class="welcome-description">Pergunta rápida, arquivo pra mexer ou tarefa longa pra eu tocar sozinha.<br>Tudo roda aqui no seu PC, e o que for arriscado eu pergunto antes.</p>
    <div class="welcome-prompts" aria-label="Ideias para começar">
      <button type="button" data-prompt="Dá uma olhada na minha pasta de Downloads e me propõe uma organização. Não move nada antes de eu aprovar."><span aria-hidden="true">↗</span><strong>Organizar uma pasta</strong><small>Eu proponho, você aprova, aí eu mexo</small></button>
      <button type="button" data-prompt="Resume no que a gente estava trabalhando nas últimas conversas e o que ficou pendente."><span aria-hidden="true">◎</span><strong>Retomar de onde parei</strong><small>Eu lembro, você não precisa</small></button>
      <button type="button" data-prompt="Quero revisar um código. Vou te passar o arquivo; me diz o que está errado antes de mexer em qualquer coisa."><span aria-hidden="true">⌘</span><strong>Revisar um código</strong><small>Eu leio antes de opinar</small></button>
    </div>
    <p class="welcome-footnote">Ou escreve do seu jeito. Eu me viro.</p>`;
  ['arrowUp', 'compass', 'code'].forEach((name, index) => {
    welcome.querySelectorAll('.welcome-prompts button > span')[index].replaceChildren(window.vernaIcons.create(name));
  });
  welcome.addEventListener('click', event => {
    const button = event.target.closest('[data-prompt]');
    if (!button || el('input').disabled) return;
    const input = el('input');
    if (input.value.trim()) {
      input.focus();
      return;
    }
    input.value = button.dataset.prompt;
    input.dispatchEvent(new Event('input', {bubbles: true}));
    input.focus();
  });
  function updateWelcome() {
    const empty = !chat.querySelector('.msg') && !el('loadEarlierMessages');
    if (empty && !welcome.isConnected) chat.append(welcome);
    welcome.hidden = !empty;
    chat.classList.toggle('is-empty', empty);
  }
  new MutationObserver(updateWelcome).observe(chat, {childList: true});
  window.addEventListener('verna:conversation', updateWelcome);
  updateWelcome();
})();
