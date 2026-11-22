/* Native modal focus management; model-supplied content is always plain text. */
let activeMenu = null;

function closeInteractiveMenu(id) {
  if (!activeMenu || activeMenu.id !== id) return;
  const {dialog, previousFocus} = activeMenu;
  activeMenu = null;
  dialog.close();
  dialog.remove();
  if (previousFocus?.isConnected) previousFocus.focus({preventScroll: true});
}

function showInteractiveMenu(payload) {
  if (activeMenu) closeInteractiveMenu(activeMenu.id);
  const dialog = document.createElement('dialog');
  dialog.className = 'modal toolkit-menu';
  dialog.setAttribute('aria-labelledby', 'toolkitMenuQuestion');
  dialog.setAttribute('aria-describedby', 'toolkitMenuHint');
  const header = document.createElement('header');
  header.className = 'menu-header';
  const eyebrow = document.createElement('p');
  eyebrow.className = 'eyebrow';
  eyebrow.textContent = 'Uma pergunta para continuar';
  const close = document.createElement('button');
  close.type = 'button';
  close.className = 'menu-close btn-ghost';
  close.setAttribute('aria-label', 'Fechar pergunta');
  close.textContent = '×';
  header.append(eyebrow, close);
  const title = document.createElement('h2');
  title.id = 'toolkitMenuQuestion';
  title.textContent = payload.question;
  const body = document.createElement('div');
  body.className = 'menu-body';
  const options = document.createElement('div');
  options.className = 'menu-options';
  options.setAttribute('role', 'group');
  options.setAttribute('aria-label', 'Alternativas');
  const buttons = [];
  const status = document.createElement('p');
  status.className = 'menu-status';
  status.setAttribute('role', 'status');
  status.setAttribute('aria-live', 'polite');
  const state = {id: payload.id, dialog, previousFocus: document.activeElement, submitting: false};
  let custom, send;

  function setSubmitting(submitting) {
    state.submitting = submitting;
    dialog.setAttribute('aria-busy', String(submitting));
    for (const control of dialog.querySelectorAll('button,textarea')) control.disabled = submitting;
    if (send) send.disabled = submitting || !custom.value.trim();
  }
  async function submit(answer) {
    if (activeMenu !== state || state.submitting) return;
    if (state.expired) { closeInteractiveMenu(payload.id); return; }
    status.textContent = 'Enviando resposta…';
    setSubmitting(true);
    try {
      const accepted = await window.pywebview.api.responder_menu(payload.id, answer);
      // A previous response must never close or unlock a newer question.
      if (activeMenu !== state) return;
      if (accepted) closeInteractiveMenu(payload.id);
      else {
        if (answer === null) { closeInteractiveMenu(payload.id); return; }
        state.expired = true;
        status.textContent = 'Esta pergunta não está mais disponível. Você pode fechar e continuar na conversa.';
        setSubmitting(false);
      }
    } catch (error) {
      if (activeMenu !== state) return;
      status.textContent = 'Não foi possível enviar. Sua resposta foi mantida; tente novamente.';
      setSubmitting(false);
    }
  }

  for (const [index, option] of (payload.options || []).entries()) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'menu-option btn-ghost';
    const number = document.createElement('span');
    number.className = 'menu-option-number';
    number.setAttribute('aria-hidden', 'true');
    number.textContent = String(index + 1).padStart(2, '0');
    const copy = document.createElement('span');
    copy.className = 'menu-option-copy';
    copy.textContent = option;
    button.append(number, copy);
    button.addEventListener('click', () => submit(option));
    buttons.push(button);
    options.append(button);
  }
  if (buttons.length) body.append(options);
  if (payload.allow_custom !== false) {
    const form = document.createElement('form');
    form.className = 'menu-custom';
    const label = document.createElement('label');
    label.htmlFor = 'toolkitMenuCustom';
    label.textContent = buttons.length ? 'Ou escreva outra resposta' : 'Sua resposta';
    custom = document.createElement('textarea');
    custom.id = 'toolkitMenuCustom';
    custom.rows = 2;
    custom.maxLength = 10000;
    custom.placeholder = 'Escreva aqui…';
    send = document.createElement('button');
    send.type = 'submit';
    send.className = 'menu-submit btn-solid';
    send.textContent = 'Enviar resposta';
    send.disabled = true;
    custom.addEventListener('input', () => { send.disabled = state.submitting || !custom.value.trim(); });
    form.addEventListener('submit', event => {
      event.preventDefault();
      if (custom.value.trim()) submit(custom.value.trim());
    });
    custom.addEventListener('keydown', event => {
      if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        if (custom.value.trim()) submit(custom.value.trim());
      }
    });
    form.append(label, custom, send);
    body.append(form);
  }
  const footer = document.createElement('footer');
  footer.className = 'menu-footer';
  const hint = document.createElement('p');
  hint.id = 'toolkitMenuHint';
  hint.className = 'menu-hint';
  hint.textContent = buttons.length ? '↑ ↓ alternativas · Enter escolher · Esc cancelar' : 'Enter enviar · Shift+Enter nova linha · Esc cancelar';
  const cancel = document.createElement('button');
  cancel.type = 'button';
  cancel.className = 'menu-cancel btn-ghost';
  cancel.textContent = 'Cancelar';
  cancel.addEventListener('click', () => submit(null));
  close.addEventListener('click', () => submit(null));
  footer.append(hint, cancel);
  dialog.append(header, title, body, status, footer);
  dialog.addEventListener('cancel', event => { event.preventDefault(); submit(null); });
  dialog.addEventListener('keydown', event => {
    if (event.key === 'Tab') {
      const focusable = [...dialog.querySelectorAll('button:not(:disabled),textarea:not(:disabled)')];
      const index = focusable.indexOf(document.activeElement);
      if (!focusable.length) { event.preventDefault(); return; }
      if (event.shiftKey && index <= 0) {
        event.preventDefault(); focusable[focusable.length - 1].focus();
      } else if (!event.shiftKey && (index === focusable.length - 1 || index < 0)) {
        event.preventDefault(); focusable[0].focus();
      }
      return;
    }
    if (state.submitting || !buttons.includes(event.target)) return;
    const index = buttons.indexOf(event.target);
    let next;
    if (event.key === 'ArrowDown') next = (index + 1) % buttons.length;
    if (event.key === 'ArrowUp') next = (index - 1 + buttons.length) % buttons.length;
    if (event.key === 'Home') next = 0;
    if (event.key === 'End') next = buttons.length - 1;
    if (next !== undefined) { event.preventDefault(); buttons[next].focus(); }
  });
  activeMenu = state;
  document.body.append(dialog);
  dialog.showModal();
  (buttons[0] || custom || cancel).focus();
}
