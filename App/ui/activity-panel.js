/* Persistent actions and reminder controls. All stored content is rendered as text. */
(() => {
  const el = (id) => document.getElementById(id);
  const panel = el("activityPanel");
  let editing = null;
  let lastAction = null;
  let viewVersion = 0;
  let zoneInitialized = false;
  const api = () => window.pywebview.api;
  const node = (tag, text, cls) => {
    const n = document.createElement(tag);
    if (text != null) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  };
  function error(message = "") {
    el("activityError").textContent = message;
    el("activityError").hidden = !message;
  }
  function button(text, run) {
    const b = node("button", text);
    b.type = "button";
    b.addEventListener("click", async () => {
      b.disabled = true;
      try { await run(); } catch (err) { error(String(err)); }
      finally { b.disabled = false; }
    });
    return b;
  }
  async function mutate(args) {
    error();
    const reply = await api().alterar_lembrete(args);
    if (!reply.ok) throw new Error(reply.error);
    const alert = document.querySelector(`[data-reminder-id="${args.id}"]`);
    if (alert) alert.remove();
    await loadReminders();
    return reply;
  }
  async function loadReminders() {
    const { items, timezone } = await api().listar_lembretes();
    if (!zoneInitialized && timezone) {
      el("reminderZone").value = el("reminderZone").defaultValue = timezone;
      zoneInitialized = true;
    }
    const list = el("remindersList");
    list.replaceChildren();
    if (!items.length) list.append(node("p", "Nenhum lembrete pendente.", "activity-hint"));
    for (const item of items) {
      const card = node("article", null, "activity-card");
      card.append(node("strong", `#${item.id} · ${item.texto}`));
      let state = item.scheduled_for
        ? `${new Intl.DateTimeFormat("pt-BR", { dateStyle: "short", timeStyle: "short", timeZone: item.timezone }).format(new Date(item.scheduled_for))} · ${item.timezone}`
        : "Sem aviso agendado";
      if (!item.scheduled_for && item.quando) state += ` · anotação antiga: ${item.quando}`;
      if (item.notified_at && !item.repeat_seconds) state = "Aviso enviado · aguardando conclusão";
      if (item.repeat_seconds) state += ` · repete a cada ${item.repeat_seconds / 60} min`;
      card.append(node("p", state, "activity-hint"));
      if (item.last_error) card.append(node("p", `Falha no aviso: ${item.last_error}`, "activity-error"));
      const buttons = node("div", null, "activity-buttons");
      buttons.append(
        button("Concluir", () => mutate({ acao: "concluir", id: item.id })),
        button("Adiar 10 min", () => mutate({ acao: "adiar", id: item.id, em_segundos: 600 })),
        button("Agendar / editar horário", () => {
          editing = item.id;
          el("reminderText").value = item.texto;
          el("reminderText").disabled = true;
          el("reminderWhen").value = item.scheduled_for ? item.scheduled_for.slice(0, 16) : "";
          el("reminderWhen").required = true;
          el("reminderZone").value = item.timezone || "America/Cuiaba";
          const repeat = String((item.repeat_seconds || 0) / 60);
          if (![...el("reminderRepeat").options].some(o => o.value === repeat)) {
            const option = node("option", `A cada ${repeat} min`);
            option.value = repeat;
            el("reminderRepeat").append(option);
          }
          el("reminderRepeat").value = repeat;
          el("saveReminder").textContent = "Salvar horário";
          el("reminderForm").scrollIntoView({ behavior: "smooth" });
          el("reminderWhen").focus();
        }),
        button("Remover", () => mutate({ acao: "remover", id: item.id }))
      );
      card.append(buttons);
      list.append(card);
    }
  }
  const statuses = { started: "Iniciada, sem resultado", returned: "Retornou", error: "Erro", declined: "Não autorizada", blocked: "Bloqueada", cancelled: "Cancelada", interrupted: "Interrompida" };
  function pretty(text) {
    try { return JSON.stringify(JSON.parse(text), null, 2); } catch { return text || ""; }
  }
  async function loadActions(more = false) {
    const version = ++viewVersion;
    const items = await api().listar_acoes(el("actionsCurrentOnly").checked, more ? lastAction : null);
    if (version !== viewVersion) return;
    const list = el("actionsList");
    if (!more) list.replaceChildren();
    if (!items.length && !more) list.append(node("p", "Nenhuma ação registrada. Os registros começam após esta atualização.", "activity-hint"));
    for (const item of items) {
      const details = node("details", null, "activity-card action-record");
      details.dataset.status = item.status;
      const date = new Date(item.started * 1000).toLocaleString();
      details.append(node("summary", `${date} · ${item.tool} · ${statuses[item.status] || item.status}`));
      const duration = item.finished ? ` · ${(item.finished - item.started).toFixed(2)} s` : "";
      details.append(node("p", `Registro #${item.id} · ${item.agent} · conversa ${item.conversation_id ?? "—"}${duration}`, "activity-hint"));
      details.append(node("h4", "Argumentos"), node("pre", pretty(item.arguments)));
      details.append(node("h4", "Resultado"), node("pre", item.result == null ? "Nenhum resultado registrado." : pretty(item.result)));
      list.append(details);
    }
    if (items.length) lastAction = items[items.length - 1].id;
    el("moreActions").hidden = items.length < 50;
  }
  async function open(which) {
    error();
    el("remindersView").hidden = which !== "reminders";
    el("actionsView").hidden = which !== "actions";
    el("remindersTab").classList.toggle("selected", which === "reminders");
    el("actionsTab").classList.toggle("selected", which === "actions");
    if (!panel.open) panel.showModal();
    try { await (which === "reminders" ? loadReminders() : loadActions()); }
    catch (err) { error(String(err)); }
  }
  el("openReminders").onclick = el("remindersTab").onclick = () => open("reminders");
  el("openActions").onclick = el("actionsTab").onclick = () => open("actions");
  el("closeActivity").onclick = () => panel.close();
  el("refreshReminders").onclick = () => loadReminders().catch(err => error(String(err)));
  el("refreshActions").onclick = el("actionsCurrentOnly").onchange = () => loadActions().catch(err => error(String(err)));
  el("moreActions").onclick = () => loadActions(true).catch(err => error(String(err)));
  el("reminderForm").onreset = () => {
    editing = null;
    el("reminderText").disabled = false;
    el("reminderWhen").required = false;
    el("saveReminder").textContent = "Adicionar";
  };
  el("reminderForm").onsubmit = async (event) => {
    event.preventDefault();
    el("saveReminder").disabled = true;
    try {
      await mutate({ acao: editing ? "agendar" : "adicionar", id: editing,
        texto: el("reminderText").value, quando: el("reminderWhen").value || null,
        timezone: el("reminderZone").value, repetir_minutos: Number(el("reminderRepeat").value) });
      el("reminderForm").reset();
    } catch (err) { error(String(err)); }
    finally { el("saveReminder").disabled = false; }
  };
  window.vernaPanels = {
    notify(item) {
      document.querySelector(`[data-reminder-id="${item.id}"]`)?.remove();
      const card = node("article", null, "activity-card");
      card.dataset.reminderId = item.id;
      card.append(node("strong", "Lembrete da Verna"), node("p", item.texto));
      const buttons = node("div", null, "activity-buttons");
      const run = async (args) => {
        try { await mutate(args); }
        catch (err) { card.append(node("p", String(err), "activity-error")); }
      };
      buttons.append(button("Concluir", () => run({ acao: "concluir", id: item.id })),
        button("Adiar 10 min", () => run({ acao: "adiar", id: item.id, em_segundos: 600 })),
        button("Fechar aviso", () => card.remove()));
      card.append(buttons);
      el("reminderAlerts").append(card);
      return true;
    }
  };
})();
