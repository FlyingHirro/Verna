/* Which backend answers the chat (llama.cpp or a Strata preset), and updates for both.
   Strata hides the llama.cpp model controls; the files tab stays because embeddings use it. */
(() => {
  const el = id => document.getElementById(id);
  const api = () => window.pywebview?.api;
  const card = document.querySelector('.runtime-card');
  const backend = el('inferenceBackend'), strata = el('strataSettings'), preset = el('strataPreset');
  const presetHint = el('strataPresetHint'), presetDefaultHint = presetHint.textContent;
  const state = el('strataState'), runtimeStatus = el('runtimeStatus');
  let current = 'llamacpp', busy = false;

  function report(message, error = false) {
    runtimeStatus.textContent = message;
    runtimeStatus.setAttribute('role', error ? 'alert' : 'status');
  }

  function applyBackend(name) {
    const changed = card.dataset.backend !== name;
    current = name;
    backend.value = name;
    card.dataset.backend = name;
    strata.hidden = name !== 'strata';
    // The llama.cpp load/generation tabs are hidden for Strata; show the tab that stays.
    // Only on a real backend change, so reopening settings keeps the tab the user picked.
    if (changed) el(name === 'strata' ? 'runtimeFilesTab' : 'runtimeLoadTab')?.click();
  }

  function describeState(info) {
    const s = info?.state || {};
    if (!info?.installed) return 'Strata não encontrado neste computador.';
    if (s.state === 'error') return s.error || 'O Strata falhou ao iniciar.';
    if (s.state === 'starting') return 'Iniciando o Strata…';
    if (s.state === 'ready') return `Rodando ${s.model || 'o modelo'} em ${s.url}${s.started_by_verna ? ' · iniciado pela Verna' : ' · iniciado no Strata'}.`;
    if (info.url) return `Conecta em ${info.url} na primeira mensagem.`;
    return 'Parado. Inicia na primeira mensagem.';
  }

  async function loadPresets(selected) {
    preset.disabled = true;
    const result = await api().listar_presets_strata();
    // "" = no preset: use whatever model is already running in Strata, never start one.
    preset.replaceChildren(Object.assign(document.createElement('option'), {value: '', textContent: 'Qualquer modelo já rodando no Strata'}));
    const rows = result?.presets || [];
    for (const row of rows) {
      const option = document.createElement('option');
      option.value = row.name;
      const context = row.context ? ` · ${Math.round(row.context / 1024)}K` : '';
      option.textContent = `${row.name}${row.model ? ` · ${row.model}` : ''}${context}${row.tuned ? ' · ajustado' : ''}`;
      preset.append(option);
    }
    if (!result?.ok) presetHint.textContent = result?.error || 'Não consegui ler os presets do Strata.';
    else if (!rows.length) presetHint.textContent = 'Nenhum preset salvo. Termine a configuração no app Strata e clique em Atualizar lista.';
    else presetHint.textContent = presetDefaultHint;
    preset.value = selected && rows.some(row => row.name === selected) ? selected : '';
    preset.disabled = false;
    return rows;
  }

  async function refresh() {
    if (!api()?.obter_backend) return;
    try {
      const info = await api().obter_backend();
      applyBackend(info.backend);
      state.textContent = describeState(info.strata);
      backend.disabled = false;
      if (info.backend === 'strata') await loadPresets(info.strata.preset);
    } catch (error) {
      report(String(error?.message || error), true);
    }
  }

  async function choose(name, presetName) {
    if (busy) return;
    busy = true;
    backend.disabled = preset.disabled = true;
    const previous = current;
    try {
      const result = await api().definir_backend(name, presetName ?? null);
      if (!result?.ok) {
        applyBackend(previous);
        report(result?.error || 'Não consegui trocar o backend.', true);
        return;
      }
      applyBackend(result.backend);
      report(result.backend === 'strata'
        ? `Usando o Strata${result.preset ? ` com o preset ${result.preset}` : ''}. O llama.cpp foi descarregado.`
        : 'Usando o llama.cpp. Um Strata iniciado pela Verna foi parado.');
      if (result.backend === 'strata' && presetName === undefined) await loadPresets(result.preset);
    } catch (error) {
      applyBackend(previous);
      report(String(error?.message || error), true);
    } finally {
      busy = false;
      backend.disabled = false;
      preset.disabled = false;
    }
  }

  backend.addEventListener('change', () => choose(backend.value));
  preset.addEventListener('change', () => choose('strata', preset.value));
  el('refreshStrataPresets').addEventListener('click', () => loadPresets(preset.value));

  // --- updates ------------------------------------------------------------------
  const llamaVersion = el('llamaVersion'), llamaLatest = el('llamaLatest');
  const strataVersion = el('strataVersion'), strataLatest = el('strataLatest');
  const updateLlama = el('updateLlama'), updateStrata = el('updateStrata'), check = el('checkUpdates');
  const rollbackGroup = el('llamaRollbackGroup'), rollback = el('llamaRollback'), rollbackButton = el('llamaRollbackButton');
  const status = el('updatesStatus');
  let checked = false, polling = null, available = {llamacpp: false, strata: false};

  function updatesStatus(message, error = false) {
    status.textContent = message;
    status.setAttribute('role', error ? 'alert' : 'status');
  }

  function setRunning(running) {
    updateLlama.disabled = running || !available.llamacpp;
    updateStrata.disabled = running || !available.strata;
    check.disabled = rollbackButton.disabled = running;
  }

  function showVersions(data) {
    const llama = data.llamacpp || {};
    const installed = llama.installed?.build;
    llamaVersion.textContent = llama.installed ? `Instalado: build ${installed} (${llama.installed.commit})` : (llama.error || 'Executável não configurado.');
    available.llamacpp = Boolean(llama.latest && (!installed || llama.latest.build > installed));
    llamaLatest.textContent = llama.latest
      ? (available.llamacpp ? `Disponível: build ${llama.latest.build} · ${Math.round((llama.latest.size || 0) / 1048576)} MB` : 'Em dia.')
      : (llama.installed && llama.error ? llama.error : '');
    const older = (llama.builds || []).filter(build => build !== installed);
    rollback.replaceChildren(...older.map(build => Object.assign(document.createElement('option'), {value: String(build), textContent: `build ${build}`})));
    rollbackGroup.hidden = !older.length;

    const s = data.strata || {};
    if (s.error) {
      strataVersion.textContent = s.error;
      strataLatest.textContent = '';
      available.strata = false;
    } else {
      strataVersion.textContent = `Engine ${s.engine?.installed || '?'} · control ${s.control?.installed || '?'}`;
      available.strata = [s.engine, s.control].some(part => part && part.status && part.status !== 'current');
      const offered = [s.engine?.status !== 'current' && s.engine?.offered ? `engine ${s.engine.offered}` : null,
                       s.control?.status !== 'current' && s.control?.offered ? `control ${s.control.offered}` : null].filter(Boolean);
      strataLatest.textContent = available.strata ? `Disponível: ${offered.join(' · ') || 'atualização'}` : 'Em dia.';
    }
    setRunning(false);
  }

  async function checkUpdates() {
    if (!api()?.verificar_atualizacoes) return;
    checked = true;
    check.disabled = true;
    try {
      showVersions(await api().verificar_atualizacoes());
    } catch (error) {
      updatesStatus(String(error?.message || error), true);
      check.disabled = false;
    }
  }

  async function poll() {
    let job;
    try {
      job = await api().status_atualizacao();
    } catch (error) {
      job = {state: 'error', error: String(error?.message || error)};
    }
    if (job.state === 'running') {
      if (job.lines?.length) updatesStatus(job.lines[job.lines.length - 1]);
      polling = setTimeout(poll, 1000);
      return;
    }
    polling = null;
    if (job.state === 'error') {
      updatesStatus(job.error || 'A atualização falhou. Nada foi trocado.', true);
      setRunning(false);
    } else {
      updatesStatus(job.lines?.[job.lines.length - 1] || 'Atualização concluída.');
      // The runtime form still holds the old llama-server path; reload it, or the next
      // "Salvar" would send the old build back and silently undo the update.
      if (String(job.kind || '').startsWith('llamacpp')) window.dispatchEvent(new Event('verna:settings'));
      await checkUpdates();
    }
  }

  async function start(kind) {
    setRunning(true);
    const result = await api().iniciar_atualizacao(kind);
    if (!result?.ok) {
      updatesStatus(result?.error || 'Não consegui iniciar a atualização.', true);
      setRunning(false);
      return;
    }
    updatesStatus('Atualizando…');
    clearTimeout(polling);
    poll();
  }

  updateLlama.addEventListener('click', () => start('llamacpp'));
  updateStrata.addEventListener('click', () => start('strata'));
  rollbackButton.addEventListener('click', () => rollback.value && start(`llamacpp-rollback:${rollback.value}`));
  check.addEventListener('click', checkUpdates);

  window.addEventListener('verna:settings', () => {
    refresh();
    if (!checked) checkUpdates();  // One GitHub/Strata check per session; "Verificar de novo" repeats it.
  });
})();
