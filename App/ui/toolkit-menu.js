/* Keyboard accessible choices and free text. All model content uses textContent. */
let activeMenu = null;

function closeInteractiveMenu(id) {
  if (!activeMenu || activeMenu.id !== id) return;
  const previousFocus = activeMenu.previousFocus;
  activeMenu.overlay.remove();
  activeMenu = null;
  if (previousFocus && previousFocus.isConnected) previousFocus.focus();
}

function showInteractiveMenu(payload) {
  if (activeMenu) closeInteractiveMenu(activeMenu.id);
  const overlay = document.createElement("div");
  overlay.className = "modal-overlay";
  const dialog = document.createElement("div");
  dialog.className = "modal toolkit-menu";
  dialog.setAttribute("role", "dialog");
  dialog.setAttribute("aria-modal", "true");
  dialog.setAttribute("aria-labelledby", "toolkitMenuQuestion");
  const title = document.createElement("p");
  title.id = "toolkitMenuQuestion";
  title.className = "modal-title";
  title.textContent = payload.question;
  dialog.append(title);
  const hint = document.createElement("p");
  hint.className = "menu-hint";
  hint.textContent = "↑ ↓ para navegar · Enter para escolher · Esc para cancelar";
  dialog.append(hint);
  const buttons = [];
  const submit = async (answer) => {
    if (!activeMenu || activeMenu.submitting) return;
    activeMenu.submitting = true;
    try {
      const accepted = await window.pywebview.api.responder_menu(payload.id, answer);
      if (accepted) closeInteractiveMenu(payload.id);
      else if (activeMenu) activeMenu.submitting = false;
    } catch (error) {
      if (activeMenu) activeMenu.submitting = false;
      hint.textContent = "Não foi possível enviar. Tente novamente.";
    }
  };
  for (const option of payload.options) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "menu-option btn-ghost";
    button.textContent = option;
    button.addEventListener("click", () => submit(option));
    buttons.push(button);
    dialog.append(button);
  }
  let custom;
  if (payload.allow_custom !== false) {
    const label = document.createElement("label");
    label.textContent = "Ou escreva sua resposta";
    custom = document.createElement("input");
    custom.type = "text";
    custom.maxLength = 10000;
    custom.placeholder = "Sua resposta…";
    label.append(custom);
    dialog.append(label);
    const send = document.createElement("button");
    send.type = "button";
    send.className = "btn-solid";
    send.textContent = "Enviar resposta";
    send.addEventListener("click", () => { if (custom.value.trim()) submit(custom.value.trim()); });
    dialog.append(send);
  }
  const cancel = document.createElement("button");
  cancel.type = "button";
  cancel.className = "btn-ghost";
  cancel.textContent = "Cancelar";
  cancel.addEventListener("click", () => submit(null));
  dialog.append(cancel);
  overlay.append(dialog);
  activeMenu = { id: payload.id, overlay, previousFocus: document.activeElement, submitting: false };
  document.body.append(overlay);
  dialog.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.preventDefault(); event.stopPropagation(); submit(null);
    } else if (event.target === custom && event.key === "Enter") {
      event.preventDefault(); if (custom.value.trim()) submit(custom.value.trim());
    } else if (["ArrowUp", "ArrowDown"].includes(event.key) && event.target !== custom) {
      event.preventDefault();
      const index = buttons.indexOf(document.activeElement);
      buttons[(index + (event.key === "ArrowDown" ? 1 : -1) + buttons.length) % buttons.length].focus();
    } else if (event.key === "Tab") {
      const focusable = [...dialog.querySelectorAll("button,input")];
      const index = focusable.indexOf(document.activeElement);
      event.preventDefault();
      focusable[(index + (event.shiftKey ? -1 : 1) + focusable.length) % focusable.length].focus();
    }
  });
  buttons[0].focus();
}
