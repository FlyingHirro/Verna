/* "Continuar": after the open conversation's latest turn was stopped, its last answer offers to
   resume. Resuming is an ordinary "Continuar" message sent through the composer's own submit,
   which the core recognizes as a request to pick the paused task back up. */
(() => {
  const RESUME_TEXT = 'Continuar';
  const NOTES = {
    cancelled: 'Você interrompeu esta resposta.',
    interrupted: 'A execução foi interrompida antes de terminar.',
    incomplete: 'Esta resposta ficou incompleta.',
    error: 'Esta resposta parou por causa de um erro.'
  };
  const RESUMABLE = new Set(Object.keys(NOTES));
  let ticket = 0, notes = 0, running = false;
  const busy = () => document.body.classList.contains('busy');

  function clear() { for (const strip of chatScroll.querySelectorAll('.message-continue')) strip.remove(); }
  function update() {
    for (const button of chatScroll.querySelectorAll('.message-continue-button')) button.disabled = busy() || running;
  }
  // The newest message row; only an answer that is the last thing said offers to continue.
  function lastMessage() { return [...chatScroll.querySelectorAll('.msg-assistant:not(.msg-stream), .msg-user')].at(-1); }

  function render(status) {
    const row = lastMessage(), bubble = row?.querySelector(':scope > .bubble');
    // Already offered here: keep the button (and keyboard focus on it) as it is.
    if (bubble?.querySelector(':scope > .message-continue')?.dataset.status === status) { update(); return; }
    clear();
    if (!row?.classList.contains('msg-assistant') || !bubble) return;
    const strip = document.createElement('div');
    strip.className = 'message-continue'; strip.dataset.status = status;
    const note = document.createElement('span');
    note.className = 'message-continue-note'; note.id = `continue-note-${++notes}`; note.textContent = NOTES[status];
    const button = document.createElement('button');
    button.type = 'button'; button.className = 'message-continue-button';
    window.vernaIcons.setButton(button, 'continue', RESUME_TEXT);
    button.title = 'Continuar a resposta de onde parou';
    button.setAttribute('aria-describedby', note.id);
    button.addEventListener('click', resume);
    strip.append(note, button);
    bubble.insertBefore(strip, bubble.querySelector(':scope > .message-actions'));
    update();
  }

  async function lastTurn() {
    if (!window.pywebview?.api?.workspace || !window.vernaWorkspace || conversaAtivaId == null) return null;
    try { return await window.vernaWorkspace.call('last_turn'); } catch { return null; }
  }
  const resumable = turn => !!turn && turn.ran && RESUMABLE.has(turn.status);

  async function check() {
    const mine = ++ticket, cid = conversaAtivaId;
    if (busy()) { clear(); return; }
    const turn = await lastTurn();
    if (mine !== ticket || cid !== conversaAtivaId || busy()) return;
    if (turn?.conversation_id !== cid) { clear(); return; }
    running = !!turn.running;
    if (resumable(turn)) render(turn.status); else clear();
  }

  async function resume(event) {
    const button = event.currentTarget;
    if (busy() || running || button.disabled) return;
    button.disabled = true;
    const cid = conversaAtivaId;
    // Another client (terminal, routine) may have started a turn here since the button appeared.
    const turn = await lastTurn();
    if (cid !== conversaAtivaId || busy()) return;
    if (!turn || turn.conversation_id !== cid) { button.disabled = false; window.vernaWorkspace?.toast('Não foi possível conferir a conversa. Tente de novo.', {type: 'error'}); return; }
    running = !!turn.running;
    if (running) { update(); window.vernaWorkspace?.toast('Aguarde a tarefa desta conversa terminar para continuar.', {type: 'warning'}); return; }
    if (!resumable(turn)) { clear(); return; }
    // The composer's own submit reads the text and attachments synchronously; the draft and
    // pending attachments come back right after, so resuming never sends or loses them.
    const draft = input.value, files = anexosSelecionados;
    anexosSelecionados = []; input.value = RESUME_TEXT;
    try { composer.requestSubmit(); } finally {
      input.value = draft; anexosSelecionados = files;
      renderizarAnexos(); input.dispatchEvent(new Event('input'));
      input.focus();
      update();  // Refused (e.g. while recording): the button comes back.
    }
  }

  let wasBusy = busy();
  new MutationObserver(() => {
    const now = busy();
    if (now !== wasBusy) {
      wasBusy = now;
      if (now) { ticket++; clear(); } else check();  // A new turn starts / a turn just ended.
    }
    update();
  }).observe(document.body, {attributes: true, attributeFilter: ['class']});
  window.addEventListener('verna:conversation', check);
  window.addEventListener('verna:request-finished', check);
  window.vernaContinue = {check, clear};
})();
