/* Numeric inputs and sliders share one draft; applying remains transactional. */
(() => {
  const el = id => document.getElementById(id);
  const form = el('runtimeForm'), fields = el('runtimeFields'), status = el('runtimeStatus');
  const runtime = {gpu_layers:'runtimeGpu', threads:'runtimeThreads', batch_size:'runtimeBatch',
    ubatch_size:'runtimeUbatch', flash_attention:'runtimeFlash', cache_type_k:'runtimeCacheK',
    cache_type_v:'runtimeCacheV', draft_mode:'runtimeDraftMode'};
  const generation = {num_predict:'runtimeOutput', thinking_budget:'runtimeThinkingBudget', temperature:'runtimeTemperature', top_k:'runtimeTopK',
    top_p:'runtimeTopP', min_p:'runtimeMinP', repeat_penalty:'runtimeRepeat', repeat_last_n:'runtimeRepeatWindow'};
  const files = {draft_model:'runtimeDraftFile', projector:'runtimeProjector', executable:'runtimeExecutable', backend:'runtimeBackend', embedding_model:'runtimeEmbedding'};
  const number = new Intl.NumberFormat('pt-BR', {maximumFractionDigits:2});
  const sliders = new Map();
  let pending = false, modelPath = null, ticket = 0, gpuMode = 'auto', gpuLimit = 1000, cpuThreads = 1;
  let unsaved = false;
  const discard = document.createElement('button'); discard.type = 'button'; discard.id = 'discardRuntime'; discard.textContent = 'Descartar ajustes'; discard.hidden = true;
  el('reloadRuntime').before(discard);
  discard.onclick = () => refresh(true);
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
  function dirty() {
    if (!pending) {
      unsaved = true; discard.hidden = false; form.closest('.runtime-card').dataset.dirty = 'true';
      el('runtimeSaveHint').textContent = 'Alterações pendentes · aplique para recarregar o modelo.';
    }
  }
  form.addEventListener('input', dirty);

  async function refresh(force = false) {
    if (pending || !window.pywebview?.api?.obter_configuracao_modelo) return;
    const current = ++ticket;
    fields.disabled = true;
    try {
      const data = await window.pywebview.api.obter_configuracao_modelo();
      if (current !== ticket) return;
      if (unsaved && modelPath === data.model_path && force !== true) { fields.disabled = false; return; }
      unsaved = false; discard.hidden = true; retry.hidden = true; form.closest('.runtime-card').dataset.dirty = 'false';
      modelPath = data.model_path;
      const layers = Number(data.model_layers);
      gpuLimit = Number.isInteger(layers) && layers > 0 ? Math.min(1000, layers + 1) : 1000;
      cpuThreads = Math.max(1, Number(data.cpu_threads) || 1);
      el('runtimeModel').textContent = data.model || 'Nenhum modelo selecionado';
      el('runtimeLoadState').textContent = data.loaded ? 'Carregado' : data.model_path ? 'Sob demanda' : 'Primeira configuração';
      el('runtimeHardware').textContent = (layers > 0 ? number.format(layers) + ' camadas + saída · ' : '') + number.format(cpuThreads) + ' threads de CPU';
      // The saved value is universal; a model trained on less runs at its own limit (shown in the launch summary).
      el('runtimeContext').value = data.launch?.context_requested ?? data.context; el('runtimeContext').max = 1048576;
      // The track spans this model's range; typing a larger value still saves it for bigger models.
      sliders.get('runtimeContext').maximum = data.model_path ? Math.min(1048576, data.max_context) : undefined;
      el('runtimeContextLimit').textContent = data.model_path ? 'Este modelo suporta até ' + number.format(data.max_context) + ' tokens; valores maiores usam esse limite.' : 'Vale para todos os modelos; cada um usa no máximo o próprio limite.';
      el('runtimeDraft').value = data.launch?.draft_requested ?? data.draft_tokens;
      el('runtimeDraftHint').textContent = data.mtp_layers ? 'MTP integrado detectado: ' + data.mtp_layers + ' camada(s). Não exige arquivo draft separado.' : 'Sem MTP integrado. Selecione um modelo auxiliar compatível para usar draft.';
      for (const [key, id] of Object.entries(runtime)) if (key !== 'gpu_layers') el(id).value = data.runtime[key];
      const gpu = data.runtime.gpu_layers;
      gpuMode = gpu === 'auto' ? 'auto' : gpu === 'all' || Number(gpu) >= gpuLimit ? 'all' : 'manual';
      el('runtimeGpu').max = gpuLimit;
      el('runtimeGpu').value = gpuMode === 'manual' ? gpu : gpuLimit;
      sliders.get('runtimeGpu').maximum = gpuLimit;
      sliders.get('runtimeThreads').maximum = cpuThreads;
      for (const info of sliders.values()) delete info.lastManual;
      for (const [key, id] of Object.entries(generation)) el(id).value = data.generation[key];
      for (const [key, id] of Object.entries(files)) el(id).value = data[key] || '';
      el('runtimePort').value = data.port;
      el('runtimeEmbeddingContext').value = data.embedding_context;
      el('runtimeEmbeddingPort').value = data.embedding_port;
      syncDependentLimits();
      for (const info of sliders.values()) syncSlider(info);
      status.textContent = data.last_error || '';
      status.setAttribute('role',data.last_error ? 'alert' : 'status');
      renderLaunch(data.launch);
      el('runtimeSaveHint').textContent = data.model_path ? 'Ajustes valem para todos os modelos. Aplicar recarrega e verifica o modelo atual.' :
        'Escolha o executável e o backend na aba Arquivos e servidor, depois aplique os ajustes. Em Modelo local, escolha a pasta e carregue o GGUF.';
      fields.disabled = false;
    } catch (error) { if (current === ticket) { status.textContent = 'Não foi possível carregar os ajustes. ' + String(error); status.setAttribute('role','alert'); retry.hidden = false; } }
  }
  const fileName = path => path ? path.split(/[\/]/).pop() : '';
  function renderLaunch(plan) {
    el('runtimeLaunch').hidden = !plan;
    if (!plan) return;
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
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (pending || !form.reportValidity()) return;
    pending = true; ticket++; fields.disabled = true;
    form.setAttribute('aria-busy','true'); status.setAttribute('role','status');
    el('applyModel').disabled = el('unloadModel').disabled = true;
    status.textContent = modelPath ? 'Carregando e verificando os ajustes…' : 'Salvando os ajustes do runtime…';
    try {
      const current = await window.pywebview.api.obter_configuracao_modelo();
      if (current.model_path !== modelPath) throw new Error('O modelo mudou. Recarregue as configurações antes de aplicar.');
      const result = await window.pywebview.api.salvar_configuracao_modelo({expected_model:modelPath, context:Number(el('runtimeContext').value),
        draft_tokens:Number(el('runtimeDraft').value), runtime:read(runtime), generation:read(generation),
        ...read(files), port:Number(el('runtimePort').value),
        embedding_context:Number(el('runtimeEmbeddingContext').value), embedding_port:Number(el('runtimeEmbeddingPort').value)});
      if (!result.ok) throw new Error(result.error);
      await inicializarNivelThinking();
      pending = false; await refresh(true);
      status.textContent = modelPath ? 'Configurações verificadas e salvas. Modelo pronto para conversar.' :
        'Runtime salvo. Escolha a pasta e carregue um GGUF em Modelo local.';
    } catch (error) { status.textContent = String(error); status.setAttribute('role','alert'); }
    finally { pending = false; fields.disabled = false; form.setAttribute('aria-busy','false'); el('applyModel').disabled = el('unloadModel').disabled = false; }
  });
  form.querySelectorAll('[data-runtime-file]').forEach(button => {
    button.addEventListener('click', async () => {
      try {
        const kind = button.dataset.runtimeFile;
        const path = await window.pywebview.api.escolher_arquivo_modelo(kind);
        if (path) { el(files[kind]).value = path; dirty(); }
      } catch (error) { status.textContent = String(error); }
    });
  });
  el('reloadRuntime').onclick = refresh;
  window.addEventListener('verna:settings', refresh);
  window.addEventListener('verna:modelchange', refresh);
})();
