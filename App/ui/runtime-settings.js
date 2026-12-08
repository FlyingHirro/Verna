/* One draft for the model choice and how it loads. Choosing a GGUF previews its limits and
   launch plan without loading; one apply loads the chosen model with these settings once. */
(() => {
  const el = id => document.getElementById(id);
  const form = el('runtimeForm'), fields = el('runtimeFields'), status = el('runtimeStatus');
  const select = el('localModelSelect');
  const pickerControls = ['localModelSelect', 'chooseModelsDirectory', 'refreshModels'];
  const runtime = {gpu_layers:'runtimeGpu', threads:'runtimeThreads', batch_size:'runtimeBatch',
    ubatch_size:'runtimeUbatch', flash_attention:'runtimeFlash', cache_type_k:'runtimeCacheK',
    cache_type_v:'runtimeCacheV', draft_mode:'runtimeDraftMode'};
  const generation = {num_predict:'runtimeOutput', thinking_budget:'runtimeThinkingBudget', temperature:'runtimeTemperature', top_k:'runtimeTopK',
    top_p:'runtimeTopP', min_p:'runtimeMinP', repeat_penalty:'runtimeRepeat', repeat_last_n:'runtimeRepeatWindow'};
  const files = {draft_model:'runtimeDraftFile', projector:'runtimeProjector', executable:'runtimeExecutable', backend:'runtimeBackend', embedding_model:'runtimeEmbedding'};
  const number = new Intl.NumberFormat('pt-BR', {maximumFractionDigits:2});
  const sliders = new Map();
  let pending = false, modelPath = null, ticket = 0, gpuMode = 'auto', gpuLimit = 1000, cpuThreads = 1;
  let unsaved = false, models = [], saved = null, previewTicket = 0, previewTimer = null;
  // Projector/draft GGUFs follow the model; after a switch the backend detects them until a preview fills them in.
  let companionsPending = false;
  const discard = el('discardRuntime');
  discard.onclick = () => { refresh(true); refreshModels(); };
  const retry = document.createElement('button'); retry.type = 'button'; retry.className = 'runtime-text-button'; retry.textContent = 'Tentar novamente'; retry.hidden = true;
  status.after(retry); retry.onclick = () => refresh();

  function showTab(name, focus = false) {
    for (const button of document.querySelectorAll('[data-runtime-tab]')) {
      const selected = button.dataset.runtimeTab === name;
      button.setAttribute('aria-selected', String(selected));
      button.tabIndex = selected ? 0 : -1;
      if (selected && focus) button.focus();
    }
    for (const panel of form.querySelectorAll('[data-runtime-panel]')) panel.hidden = panel.dataset.runtimePanel !== name;
  }
  const tabs = [...document.querySelectorAll('[data-runtime-tab]')];
  tabs.forEach((tab, index) => {
    tab.addEventListener('click', () => showTab(tab.dataset.runtimeTab));
    tab.addEventListener('keydown', event => {
      let target;
      if (event.key === 'ArrowRight') target = (index + 1) % tabs.length;
      if (event.key === 'ArrowLeft') target = (index - 1 + tabs.length) % tabs.length;
      if (event.key === 'Home') target = 0;
      if (event.key === 'End') target = tabs.length - 1;
      if (target !== undefined) { event.preventDefault(); showTab(tabs[target].dataset.runtimeTab, true); }
    });
  });
  form.addEventListener('invalid', event => {
    const panel = event.target.closest('[data-runtime-panel]');
    if (panel) showTab(panel.dataset.runtimePanel);
  }, true);
  form.querySelectorAll('.runtime-help').forEach(button => {
    button.addEventListener('click', () => {
      const hint = el(button.getAttribute('aria-controls'));
      hint.hidden = !hint.hidden;
      button.setAttribute('aria-expanded', String(!hint.hidden));
    });
  });

  function bounds(info) {
    const minimum = Math.max(info.autoValue === 0 ? 1 : 0, Number(info.input.min));
    // Exact numeric entry can retain a supported value outside the slider's usual presets.
    const maximum = Math.max(minimum + 1, info.maximum ?? Number(info.input.max), Number(info.input.value) || 0);
    return {minimum, maximum};
  }
  function position(info, value) {
    const {minimum, maximum} = bounds(info);
    if (info.scale === 'linear') return value;
    if (info.scale === 'powers') return Math.log2(Math.max(minimum, value) / minimum);
    const base = Math.max(64, minimum);
    const low = Math.log2(1 + minimum / base), high = Math.log2(1 + maximum / base);
    return 1000 * (Math.log2(1 + Math.max(minimum, value) / base) - low) / (high - low);
  }
  function valueAt(info, value) {
    const {minimum, maximum} = bounds(info);
    if (info.scale === 'linear') return value;
    if (info.scale === 'powers') return Math.min(maximum, minimum * 2 ** value);
    if (value <= 0) return minimum;
    if (value >= 1000) return maximum;
    const base = Math.max(64, minimum), low = Math.log2(1 + minimum / base), high = Math.log2(1 + maximum / base);
    const raw = base * (2 ** (low + value / 1000 * (high - low)) - 1);
    return Math.max(minimum, Math.min(maximum, Math.round(raw / info.snap) * info.snap));
  }
  function syncSlider(info) {
    const value = Number(info.input.value);
    if (!Number.isFinite(value) || info.input.value === '') return;
    const {minimum, maximum} = bounds(info);
    const automatic = info.input.id === 'runtimeGpu' ? gpuMode === 'auto' : info.autoValue !== undefined && value === info.autoValue;
    if (!automatic) info.lastManual = value;
    info.input.hidden = automatic;
    info.input.disabled = automatic;
    info.badge.hidden = !automatic || Boolean(info.autoToggle);
    if (info.autoToggle) info.autoToggle.checked = automatic;
    info.range.disabled = automatic;
    info.range.min = info.scale === 'linear' ? minimum : 0;
    info.range.max = info.scale === 'linear' ? maximum : info.scale === 'powers' ? Math.ceil(Math.log2(maximum / minimum)) : 1000;
    info.range.step = info.scale === 'linear' ? info.input.step || 1 : 1;
    info.range.value = position(info, automatic ? info.lastManual ?? maximum : value);
    info.range.setAttribute('aria-valuetext', automatic ? 'Automático' : number.format(value));
    const fraction = (Number(info.range.value) - Number(info.range.min)) / (Number(info.range.max) - Number(info.range.min));
    info.range.style.setProperty('--range-progress', Math.max(0, Math.min(100, fraction * 100)) + '%');
    info.ends.firstChild.textContent = info.input.id === 'runtimeGpu' ? '0 · CPU' : number.format(minimum);
    info.ends.lastChild.textContent = info.input.id === 'runtimeGpu' ? number.format(gpuLimit) + ' · GPU' : number.format(maximum);
    if (info.input.id === 'runtimeGpu') {
      el('runtimeGpuAuto').checked = automatic;
      el('runtimeGpuSummary').textContent = automatic ? 'Ajuste conforme a VRAM disponível' :
        value === 0 ? 'Modelo na CPU' : (gpuMode === 'all' || value >= gpuLimit) ? 'Offload máximo · inclui saída' : number.format(value) + ' de ' + number.format(gpuLimit) + ' camadas';
    }
  }
  function setValue(info, value, changed = true) {
    if (info.input.id === 'runtimeGpu') gpuMode = 'manual';
    info.input.value = Math.round(value * 10000) / 10000;
    syncSlider(info);
    if (changed) info.input.dispatchEvent(new Event('input', {bubbles:true}));
  }
  for (const row of form.querySelectorAll('[data-slider]')) {
    const input = row.querySelector('input[type="number"]');
    const range = document.createElement('input'); range.type = 'range'; range.id = input.id + 'Range'; range.className = 'runtime-range';
    range.setAttribute('aria-label', row.querySelector('label').textContent + ' · slider');
    const hintId = row.querySelector('.runtime-hint').id;
    range.setAttribute('aria-describedby', hintId);
    input.setAttribute('aria-describedby', hintId);
    const ends = document.createElement('div'); ends.className = 'runtime-range-ends'; ends.append(document.createElement('span'), document.createElement('span'));
    const badge = document.createElement('span'); badge.className = 'runtime-auto-value'; badge.textContent = 'Auto'; badge.hidden = true;
    row.querySelector('.runtime-control-value').append(badge);
    row.append(range, ends);
    const info = {input, range, ends, badge, scale:row.dataset.slider, snap:Number(row.dataset.snap) || 1};
    if (row.dataset.autoValue !== undefined) {
      info.autoValue = Number(row.dataset.autoValue);
      const label = document.createElement('label'); label.className = 'runtime-auto-toggle';
      const toggle = document.createElement('input'); toggle.type = 'checkbox'; toggle.id = input.id + 'Auto';
      toggle.setAttribute('aria-label', row.querySelector('label').textContent + ' automático');
      label.append(toggle, document.createTextNode('Auto'));
      row.querySelector('.runtime-control-value').prepend(label);
      info.autoToggle = toggle;
      toggle.addEventListener('change', () => {
        const fallback = input.id === 'runtimeThreads' ? Math.max(1, Math.floor(cpuThreads / 2)) : Math.floor(Number(el('runtimeOutput').value) * .75);
        setValue(info, toggle.checked ? info.autoValue : info.lastManual ?? fallback);
      });
    }
    range.addEventListener('input', () => setValue(info, valueAt(info, Number(range.value))));
    // Logarithmic tracks still advance predictably with the keyboard.
    range.addEventListener('keydown', event => {
      if (info.scale !== 'log' || !['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(event.key)) return;
      event.preventDefault();
      const {minimum, maximum} = bounds(info);
      const step = Math.max(info.snap, Math.round(Number(input.value) * .05 / info.snap) * info.snap);
      const direction = ['ArrowRight','ArrowUp'].includes(event.key) ? 1 : -1;
      setValue(info, Math.max(minimum, Math.min(maximum, Number(input.value) + direction * step)));
    });
    input.addEventListener('input', () => {
      if (input.id === 'runtimeGpu') gpuMode = 'manual';
      syncSlider(info);
    });
    sliders.set(input.id, info);
  }

  function syncDependentLimits(adjust = false) {
    const batch = Number(el('runtimeBatch').value), micro = el('runtimeUbatch');
    if (adjust && Number.isFinite(batch) && batch >= 32 && Number(micro.value) > batch) micro.value = batch;
    sliders.get('runtimeUbatch').maximum = Math.max(32, batch || 32);
    const output = Number(el('runtimeOutput').value);
    sliders.get('runtimeThinkingBudget').maximum = Math.max(1, output || 4096);
    syncSlider(sliders.get('runtimeUbatch'));
    syncSlider(sliders.get('runtimeThinkingBudget'));
  }
  el('runtimeBatch').addEventListener('input', () => syncDependentLimits(true));
  el('runtimeOutput').addEventListener('input', () => syncDependentLimits());
  el('runtimeGpuAuto').addEventListener('change', event => {
    const info = sliders.get('runtimeGpu');
    gpuMode = event.target.checked ? 'auto' : 'manual';
    info.input.value = info.lastManual ?? gpuLimit;
    syncSlider(info);
    dirty();
  });
  el('runtimeGpuAll').addEventListener('click', () => {
    gpuMode = 'all'; el('runtimeGpu').value = gpuLimit; syncSlider(sliders.get('runtimeGpu')); dirty();
  });
  const api = () => window.pywebview?.api;
  const fileName = path => path ? path.split(/[\\/]/).pop() : '';
  const card = form.closest('.runtime-card');
  const targetModel = () => select.value || modelPath || null;
  const switching = () => Boolean(select.value) && select.value !== modelPath;

  function describeImatrix(info) {
    if (!info) return 'sem imatrix';
    const source = info.dataset || info.file;
    return `imatrix aplicada na quantização${source ? `: ${source}` : ''}${info.chunks ? ` (${info.chunks} chunks)` : ''}${info.companion ? ` · ${info.companion} está nesta pasta` : ''}`;
  }
  function describeModel() {
    const model = models.find(m => m.path === select.value);
    el('modelMetadata').textContent = model ? `${model.architecture} · ${model.layers ?? '?'} camadas · contexto máximo ${number.format(model.context)} · pensamento: ${model.thinking_values?.some(value => value) ? 'detectado no template' : 'não detectado'} · ${describeImatrix(model.imatrix)}` : 'Nenhum GGUF de chat encontrado.';
  }
  function updateActions() {
    const target = targetModel();
    el('saveRuntime').textContent = target ? (switching() ? 'Carregar este modelo' : 'Carregar modelo') : 'Salvar';
    el('saveRuntimeOnly').hidden = !target;
    el('unloadModel').disabled = pending || !saved?.loaded;
    let hint;
    if (!unsaved) hint = modelPath ? 'Ajustes valem para todos os modelos. Carregar aplica o modelo escolhido com estes ajustes.'
      : 'Escolha um GGUF acima e, em Arquivos e servidor, o executável e o backend. Carregar faz tudo de uma vez.';
    else if (switching()) hint = `Trocar para ${fileName(select.value)}: Carregar inicia esse modelo já com estes ajustes, em uma única carga.`;
    else hint = modelPath ? 'Alterações pendentes · Carregar reinicia o modelo com elas; Salvar sem carregar aplica na próxima mensagem.' : 'Alterações pendentes · salve para guardar o runtime.';
    el('runtimeSaveHint').textContent = hint;
  }
  function dirty() {
    if (pending) return;
    unsaved = true; discard.hidden = false; card.dataset.dirty = 'true';
    updateActions();
    schedulePreview();
  }
  form.addEventListener('input', dirty);

  async function refreshModels() {
    try {
      const data = await api()?.listar_modelos?.();
      if (!data) return;
      models = data.models;
      // A pending choice survives refreshes; otherwise the list shows the saved model.
      const keep = unsaved && models.some(m => m.path === select.value) ? select.value : null;
      el('modelsDirectory').textContent = data.directory || 'Escolha a pasta que contém seus arquivos GGUF.';
      el('openModelsDirectory').disabled = !data.directory;
      select.replaceChildren(...models.map(m => {
        const option = document.createElement('option'); option.value = m.path;
        option.textContent = m.name + ' · ' + fileName(m.path);
        option.selected = keep ? m.path === keep : m.selected;
        return option;
      }));
      if (data.errors.length) { status.textContent = `${data.errors.length} arquivo(s) não puderam ser lidos. Verifique a pasta e atualize a lista.`; status.setAttribute('role','status'); }
      describeModel();
      updateActions();
    } catch (error) { status.textContent = String(error); status.setAttribute('role','alert'); }
  }
  select.addEventListener('change', () => {
    describeModel();
    if (switching()) {
      companionsPending = true;
      el('runtimeProjector').value = el('runtimeDraftFile').value = '';
    } else if (saved) {
      // Back to the saved model: its own companion files apply again.
      companionsPending = false;
      el('runtimeProjector').value = saved.projector || '';
      el('runtimeDraftFile').value = saved.draft_model || '';
    }
    dirty();
  });
  el('refreshModels').onclick = refreshModels;
  el('chooseModelsDirectory').onclick = async () => {
    try { await api()?.escolher_pasta_modelos?.(); await refreshModels(); if (unsaved) schedulePreview(); }
    catch (error) { status.textContent = String(error); status.setAttribute('role','alert'); }
  };
  el('openModelsDirectory').onclick = () => api()?.abrir_pasta_modelos?.();

  // Model capabilities: the saved model's on refresh, the chosen one's in previews.
  function applyModelInfo(data) {
    const layers = Number(data.model_layers);
    gpuLimit = Number.isInteger(layers) && layers > 0 ? Math.min(1000, layers + 1) : 1000;
    cpuThreads = Math.max(1, Number(data.cpu_threads) || 1);
    el('runtimeHardware').textContent = (layers > 0 ? number.format(layers) + ' camadas + saída · ' : '') + number.format(cpuThreads) + ' threads de CPU';
    // The track spans this model's range; typing a larger value still saves it for bigger models.
    sliders.get('runtimeContext').maximum = data.model_path ? Math.min(1048576, data.max_context) : undefined;
    el('runtimeContextLimit').textContent = data.model_path ? 'Este modelo suporta até ' + number.format(data.max_context) + ' tokens; valores maiores usam esse limite.' : 'Vale para todos os modelos; cada um usa no máximo o próprio limite.';
    el('runtimeDraftHint').textContent = data.mtp_layers ? 'MTP integrado detectado: ' + data.mtp_layers + ' camada(s). Não exige arquivo draft separado.' : 'Sem MTP integrado. Selecione um modelo auxiliar compatível para usar draft.';
    el('runtimeGpu').max = gpuLimit;
    if (gpuMode !== 'manual') el('runtimeGpu').value = gpuLimit;
    sliders.get('runtimeGpu').maximum = gpuLimit;
    sliders.get('runtimeThreads').maximum = cpuThreads;
  }
  function syncAll() { syncDependentLimits(); for (const info of sliders.values()) syncSlider(info); }

  function renderState(data) {
    saved = data;
    el('runtimeModel').textContent = data.model ? `Salvo: ${data.model} · ${data.loaded ? 'carregado agora' : 'carrega ao enviar uma mensagem'}` : 'Nenhum modelo salvo ainda';
    el('runtimeLoadState').textContent = data.loaded ? 'Carregado' : data.model_path ? 'Sob demanda' : 'Primeira configuração';
  }

  async function refresh(force = false) {
    if (pending || !api()?.obter_configuracao_modelo) return;
    const current = ++ticket;
    fields.disabled = true;
    try {
      const data = await api().obter_configuracao_modelo();
      if (current !== ticket) return;
      retry.hidden = true;
      const externalChange = saved && data.model_path !== modelPath;
      renderState(data);
      if (unsaved && force !== true) {
        // Pending choices stay; the saved model only matters as the base they apply to.
        if (externalChange) { status.textContent = `O modelo salvo mudou para ${data.model || 'nenhum'} em outro lugar. Suas escolhas continuam pendentes.`; status.setAttribute('role','status'); }
        modelPath = data.model_path;
        fields.disabled = false; updateActions();
        return;
      }
      unsaved = false; companionsPending = false; discard.hidden = true; card.dataset.dirty = 'false';
      modelPath = data.model_path;
      if (select.value !== (modelPath || '') && [...select.options].some(o => o.value === modelPath)) { select.value = modelPath; describeModel(); }
      const gpu = data.runtime.gpu_layers;
      gpuMode = gpu === 'auto' ? 'auto' : 'manual';
      applyModelInfo(data);
      if (gpu === 'all' || (gpu !== 'auto' && Number(gpu) >= gpuLimit)) gpuMode = 'all';
      el('runtimeGpu').value = gpuMode === 'manual' ? gpu : gpuLimit;
      // The saved value is universal; a model trained on less runs at its own limit (shown in the launch summary).
      el('runtimeContext').value = data.launch?.context_requested ?? data.context; el('runtimeContext').max = 1048576;
      el('runtimeDraft').value = data.launch?.draft_requested ?? data.draft_tokens;
      for (const [key, id] of Object.entries(runtime)) if (key !== 'gpu_layers') el(id).value = data.runtime[key];
      for (const info of sliders.values()) delete info.lastManual;
      for (const [key, id] of Object.entries(generation)) el(id).value = data.generation[key];
      for (const [key, id] of Object.entries(files)) el(id).value = data[key] || '';
      el('runtimePort').value = data.port;
      el('runtimeEmbeddingContext').value = data.embedding_context;
      el('runtimeEmbeddingPort').value = data.embedding_port;
      syncAll();
      status.textContent = data.last_error || '';
      status.setAttribute('role', data.last_error ? 'alert' : 'status');
      renderLaunch(data.launch, null, false);
      fields.disabled = false;
      updateActions();
    } catch (error) { if (current === ticket) { status.textContent = 'Não foi possível carregar os ajustes. ' + String(error); status.setAttribute('role','alert'); retry.hidden = false; } }
  }

  function renderLaunch(plan, problem, preview) {
    el('runtimeLaunchNote').textContent = preview
      ? 'Prévia com as escolhas pendentes; nada foi carregado nem salvo.'
      : 'Configuração salva. Os ajustes valem para todos os modelos; o projetor de visão e o modelo draft acompanham o GGUF escolhido.';
    el('runtimeLaunch').hidden = !plan && !problem;
    el('runtimeLaunch').dataset.preview = String(Boolean(preview));
    if (!plan) {
      el('runtimeLaunchList').replaceChildren(...(problem ? [Object.assign(document.createElement('dt'), {textContent:'Problema'}), Object.assign(document.createElement('dd'), {textContent:problem})] : []));
      if (problem) el('runtimeLaunchList').lastChild.dataset.off = '';
      el('runtimeLaunchCommand').textContent = '';
      return;
    }
    const gpu = plan.gpu_layers === 'auto' ? 'Automático (conforme a VRAM)' : plan.gpu_layers === 'all' ? 'Todas as camadas' : `${plan.gpu_layers} camadas`;
    const rows = [
      ['Modelo', fileName(plan.model)],
      ['Projetor de visão', plan.projector ? fileName(plan.projector) : 'Nenhum'],
      ['Contexto', `${number.format(plan.context)} tokens`, plan.context_limited && `ajuste de ${number.format(plan.context_requested)}; limite deste modelo`],
      ['Camadas na GPU', gpu],
      ['Threads de CPU', plan.threads ? String(plan.threads) : 'Automático'],
      ['Batch / microbatch', `${plan.batch_size} / ${plan.ubatch_size}`],
      ['Flash Attention', {auto:'Automático', on:'Ligada', off:'Desligada'}[plan.flash_attention] || plan.flash_attention],
      ['Cache KV (K / V)', `${plan.cache_type_k} / ${plan.cache_type_v}`],
      plan.draft ? ['Decodificação especulativa', `${plan.draft} tokens · ${plan.draft_mode === 'mtp' ? 'MTP' : 'modelo draft ' + fileName(plan.draft_model)}`]
        : ['Decodificação especulativa', 'Desligada', plan.draft_off_reason && `${plan.draft_requested} tokens ajustados, inativos: ${plan.draft_off_reason}`, Boolean(plan.draft_off_reason)],
    ];
    if (plan.inkling2_experts_on_cpu) rows.push(['Inkling 2', 'Especialistas fora do loop na CPU']);
    if (problem) rows.push(['Não vai carregar', problem, null, true]);
    el('runtimeLaunchList').replaceChildren(...rows.flatMap(([label, value, note, off]) => {
      const dt = document.createElement('dt'), dd = document.createElement('dd');
      dt.textContent = label; dd.textContent = note ? `${value} (${note})` : value;
      if (off) dd.dataset.off = '';
      return [dt, dd];
    }));
    const quote = arg => /[\s"]/.test(arg) ? `"${arg.replace(/"/g, '\\"')}"` : arg;
    el('runtimeLaunchCommand').textContent = plan.command ? plan.command.map(quote).join(' ')
      : plan.command_error || 'Escolha o executável llama-server na aba Arquivos e servidor.';
  }

  function read(values) {
    return Object.fromEntries(Object.entries(values).map(([key,id]) => {
      if (key === 'gpu_layers') return [key, gpuMode === 'manual' ? Number(el(id).value) : gpuMode];
      const field = el(id), value = field.value.trim();
      return [key, field.type === 'number' ? Number(value) : value];
    }));
  }
  // The whole draft, model included, as one change set for preview and apply.
  function changes(load) {
    const chosenFiles = read(files);
    if (companionsPending) { delete chosenFiles.projector; delete chosenFiles.draft_model; }
    return {expected_model:modelPath, model:targetModel(), load, context:Number(el('runtimeContext').value),
      draft_tokens:Number(el('runtimeDraft').value), runtime:read(runtime), generation:read(generation),
      ...chosenFiles, port:Number(el('runtimePort').value),
      embedding_context:Number(el('runtimeEmbeddingContext').value), embedding_port:Number(el('runtimeEmbeddingPort').value)};
  }

  function schedulePreview() {
    clearTimeout(previewTimer);
    if (!api()?.previsualizar_configuracao_modelo) return;
    previewTimer = setTimeout(runPreview, 200);
  }
  async function runPreview() {
    // Read validity without checkValidity(): it fires `invalid`, which jumps to that field's tab.
    // Only an explicit save (reportValidity) should move the user to the tab with the problem.
    if (pending || !unsaved || [...form.elements].some(field => !field.validity.valid)) return;
    const current = ++previewTicket, model = targetModel();
    try {
      const result = await api().previsualizar_configuracao_modelo(changes(true));
      if (current !== previewTicket || pending || !unsaved) return;
      if (!result.ok) { renderLaunch(null, result.error, true); return; }
      if (companionsPending && result.model_path && model === select.value) {
        el('runtimeProjector').value = result.projector || '';
        el('runtimeDraftFile').value = result.draft_model || '';
        companionsPending = false;
      }
      applyModelInfo(result);
      syncAll();
      renderLaunch(result.launch, result.error, true);
    } catch (error) { if (current === previewTicket) renderLaunch(null, String(error), true); }
  }

  function setBusy(busy) {
    pending = busy; fields.disabled = busy;
    for (const id of pickerControls) el(id).disabled = busy;
    form.setAttribute('aria-busy', String(busy));
    el('saveRuntimeOnly').disabled = busy;
    updateActions();
  }
  async function apply(load) {
    if (pending || !form.reportValidity()) return;
    const target = targetModel(), switchingModel = switching();
    clearTimeout(previewTimer); previewTicket++; ticket++;
    setBusy(true); status.setAttribute('role','status');
    status.textContent = !target ? 'Salvando os ajustes do runtime…' : !load ? 'Salvando sem carregar…'
      : switchingModel ? `Carregando ${fileName(target)} com estes ajustes…` : 'Carregando e verificando os ajustes…';
    try {
      const current = await api().obter_configuracao_modelo();
      if (current.model_path !== modelPath) throw new Error('O modelo salvo mudou em outro lugar. Descarte os ajustes ou recarregue a página de configurações.');
      const result = await api().salvar_configuracao_modelo(changes(load));
      if (!result.ok) throw new Error(result.error);
      if (typeof inicializarNivelThinking === 'function') await inicializarNivelThinking();
      setBusy(false); await refresh(true); await refreshModels();
      status.textContent = !target ? 'Runtime salvo. Escolha um GGUF acima e carregue.'
        : !load ? 'Configurações salvas. O modelo carrega com elas ao enviar a próxima mensagem.'
        : 'Configurações verificadas e salvas. Modelo pronto para conversar.';
    } catch (error) { status.textContent = String(error).replace(/^Error: /, ''); status.setAttribute('role','alert'); }
    finally { if (pending) setBusy(false); fields.disabled = false; }
  }
  form.addEventListener('submit', event => { event.preventDefault(); apply(true); });
  el('saveRuntimeOnly').addEventListener('click', () => apply(false));

  el('unloadModel').addEventListener('click', async () => {
    setBusy(true); status.setAttribute('role','status'); status.textContent = 'Descarregando o modelo…';
    try {
      const result = await api().descarregar_modelo();
      if (!result.ok) throw new Error(result.error);
      setBusy(false); await refresh();
      status.textContent = 'Modelo descarregado. Carrega de novo ao enviar uma mensagem ou ao clicar em Carregar modelo.';
    } catch (error) { status.textContent = String(error).replace(/^Error: /, ''); status.setAttribute('role','alert'); }
    finally { if (pending) setBusy(false); fields.disabled = false; updateActions(); }
  });

  form.querySelectorAll('[data-runtime-file]').forEach(button => {
    button.addEventListener('click', async () => {
      try {
        const kind = button.dataset.runtimeFile;
        const path = await api().escolher_arquivo_modelo(kind);
        if (path) {
          el(files[kind]).value = path;
          if (kind === 'projector' || kind === 'draft_model') companionsPending = false;
          dirty();
        }
      } catch (error) { status.textContent = String(error); }
    });
  });
  // Typing a companion path by hand is an explicit choice too.
  for (const id of ['runtimeProjector', 'runtimeDraftFile']) el(id).addEventListener('input', () => { companionsPending = false; });
  window.addEventListener('verna:settings', () => { refresh(); refreshModels(); });
})();
