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
  const controls = {theme: 'themePreference', font: 'fontPreference', scale: 'scalePreference', width: 'widthPreference'};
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
    <p class="eyebrow">UM NOVO COMEÇO</p>
    <h1 id="welcomeTitle">O que vamos<br><em>criar hoje?</em></h1>
    <p class="welcome-description">Uma ideia, uma pergunta, um próximo passo.<br>Vamos encontrar o caminho juntos.</p>
    <div class="welcome-prompts" aria-label="Ideias para começar">
      <button type="button" data-prompt="Me ajude a transformar uma ideia em um plano de ação."><span aria-hidden="true">↗</span><strong>Dar forma a uma ideia</strong><small>Do primeiro rascunho ao próximo passo</small></button>
      <button type="button" data-prompt="Quero pesquisar um assunto. Me ajude a definir o foco e comparar fontes."><span aria-hidden="true">◎</span><strong>Explorar um assunto</strong><small>Novas perspectivas, boas referências</small></button>
      <button type="button" data-prompt="Me ajude a entender e melhorar um código. Vou compartilhar o contexto."><span aria-hidden="true">⌘</span><strong>Construir algo novo</strong><small>Uma mão para o seu próximo projeto</small></button>
    </div>
    <p class="welcome-footnote">Escolha um ponto de partida ou escreva com suas palavras.</p>`;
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
