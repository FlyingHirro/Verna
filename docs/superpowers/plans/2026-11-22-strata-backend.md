# Strata Backend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let Verna chat through Strata (chosen by preset in Settings) as an alternative to llama.cpp, and update both backends from Settings.

**Architecture:** A small dispatcher (`tools/inference_backend.py`) picks the active chat backend from `config/inference.json`. The app's chat call sites go through it. `tools/strata_backend/` drives the Strata CLI (JSON output) for lifecycle, and talks to Strata's OpenAI-compatible server with a client that reuses the llama.cpp request builder and stream parser. `tools/backend_updates.py` checks and installs updates for both, as background jobs exposed to the pywebview UI.

**Tech Stack:** Python 3 (stdlib `subprocess`, `zipfile`, `hashlib`, `httpx`), unittest/pytest, vanilla JS + pywebview bridge, Playwright frontend tests.

**Spec:** `docs/superpowers/specs/2026-11-22-strata-backend-design.md`

## Global Constraints

- Missing `config/inference.json` ⇒ backend `llamacpp`; existing behaviour unchanged.
- Strata is loopback only (`127.0.0.1` / `localhost`).
- Never stop a Strata instance Verna did not start.
- Never run the llama.cpp chat runtime and a Strata model at the same time; `switch()` releases the other first.
- No silent fallback from Strata to llama.cpp.
- Embeddings always use the llama.cpp embedding runtime.
- Subprocess calls use argument lists, never shell strings, and always have a timeout.
- llama.cpp updates come from `ggml-org/llama.cpp` GitHub releases. Builds are tagged `b<N>` and published as **prereleases**, so `releases/latest` (which points at `v1.0.0`) is wrong. Use `GET /repos/ggml-org/llama.cpp/releases?per_page=10`, take the highest `b<N>` tag, and pick the asset matching `^llama-b\d+-bin-win-rocm-[\d.]+-x64\.zip$`, verifying the API's `digest` (`sha256:…`).
- New UI copy in Portuguese, matching the page.

## Review Focus

1. Strata selected, no preset, nothing running → first message fails with the exact Portuguese error, not a hang or a traceback (Task 4 test `test_no_preset_and_nothing_running_raises_clear_error`).
2. Strata instance started from the Strata app (not by Verna) → Verna exit and switching to llama.cpp must leave it running (Task 4 test `test_stop_if_ours_leaves_foreign_instance`).
3. Update clicked while a reply is generating → refused with a message, nothing downloaded (Task 6 test `test_update_refused_while_generating`).
4. llama.cpp download corrupted (digest mismatch) or the new build fails `--version` → config untouched, new folder removed (Task 6 tests `test_digest_mismatch_keeps_config`, `test_failed_test_start_keeps_config`).
5. Strata server returns 401 (key changed after a Strata restart) → the key is re-read once from `launch --show-key` before failing (Task 4 test `test_401_rereads_key_once`).

---

### Task 1: Backend dispatcher, routing llama.cpp through it

**Files:**
- Create: `tools/inference_backend.py`
- Modify: `tools/inference_support.py:18-19`, `tools/inference_support.py` (telemetry `'backend'` value), `App/engine.py` (`stop`, `aquecer_prefixo_em_segundo_plano`), `App/verna_core.py:652,659`, `App/verna_ui_bridge.py:212-218,235`, `App/runtime_services.py` (`stop`), `App/local_host.py:524`, `tools/inference_metrics.py` (`runtime_snapshot`)
- Test: `tests/test_inference_backend.py`

**Interfaces:**
- Produces, in `tools/inference_backend.py`:
  - `config_path() -> Path`: `$VERNA_INFERENCE_CONFIG` or `<root>/config/inference.json`
  - `load_config() -> dict`: `{"backend": "llamacpp"|"strata", "strata": {"preset": str|None, "cli": str|None, "url": str|None, "api_key": str|None}}`, with defaults filled in for a missing or partial file
  - `save_config(config: dict) -> None`: atomic write (tmp + replace)
  - `name() -> str`: the active backend name
  - `active()`: the backend module; `tools.llamacpp_backend.factory` for llamacpp, `tools.strata_backend.factory` for strata (imported lazily)
  - Pass-throughs to `active()`: `create_client(timeout, client_kwargs=None)`, `metadata(model=None) -> dict`, `runtime_loaded() -> bool`, `runtime_settings() -> dict`, `unload_model() -> dict`
  - `shutdown() -> None`: calls both backends' `shutdown()` (Strata only if its module was imported)
  - `switch(backend: str, preset: str|None = None) -> dict` is added in Task 5

- [ ] **Step 1: Write failing tests** in `tests/test_inference_backend.py`:
  - `test_missing_config_defaults_to_llamacpp`: point `VERNA_INFERENCE_CONFIG` at a temp path that doesn't exist; `name() == 'llamacpp'`; `load_config()['strata'] == {'preset': None, 'cli': None, 'url': None, 'api_key': None}`.
  - `test_unknown_backend_value_falls_back_to_llamacpp`: file with `{"backend": "ollama"}` → `name() == 'llamacpp'`.
  - `test_save_then_load_roundtrip`.
  - `test_inference_client_routes_through_dispatcher`: patch `tools.inference_backend.create_client`; `inference_support.inference_client(timeout=5).client is` the mock.
  - `test_telemetry_reports_active_backend`: patch `tools.inference_backend.name` to return `'strata'`; the entry recorded by `MeasuredClient` has `backend == 'strata'`.
- [ ] **Step 2:** `.venv/Scripts/python.exe -m pytest tests/test_inference_backend.py -q` → FAIL (module missing).
- [ ] **Step 3:** Implement the module, and switch the listed call sites to `from tools import inference_backend`. `verna_ui_bridge.status_inferencia` uses `inference_backend.name()` for `backend` and for filtering `requests`. `test_llamacpp_optional_provider.test_client_routes_to_the_managed_llamacpp_factory` should still pass because the dispatcher delegates to the llama factory.
- [ ] **Step 4:** Run the new tests, plus `tests/test_llamacpp_settings.py tests/test_llamacpp_optional_provider.py tests/test_inference_metrics.py tests/test_engine.py` → PASS.
- [ ] **Step 5:** Commit `feat(inference): backend dispatcher with config/inference.json`.

### Task 2: Strata CLI wrapper

**Files:**
- Create: `tools/strata_backend/__init__.py`, `tools/strata_backend/cli.py`
- Test: `tests/test_strata_cli.py`

**Interfaces:**
- Produces, in `tools/strata_backend/cli.py`:
  - `class StrataError(RuntimeError)`
  - `locate(configured: str|None = None) -> Path`: `configured` if it exists, else `%LOCALAPPDATA%\Programs\Strata\control\bin\strata.cmd`, else `shutil.which('strata')`. Otherwise raise `StrataError('Strata não encontrado. Instale o Strata ou informe o caminho do strata.cmd.')`
  - `run_json(args: list[str], timeout: float, configured: str|None = None) -> dict`: runs `[locate(), *args, '--output', 'json']` with `CREATE_NO_WINDOW`, env `PYTHONUTF8=1`, captures output, and parses the **last** stdout line that starts with `{`. Raises `StrataError(payload['error'])` on `ok: false`, `StrataError` with stderr tail on nonzero exit with no JSON, and `StrataError('Strata não respondeu em Ns.')` on timeout.
  - `run_text(args, timeout, configured=None) -> str`: same without JSON (for `launch --show-key`)
  - `presets(configured=None) -> list[dict]`: `run_json(['launch','--list-presets'], 30)['presets']`
  - `running(configured=None) -> list[dict]`: `run_json(['launch','--status'], 30)['running']` (rows: `name, profile, state, port, url, host, config`)
  - `show_key(preset: str|None, configured=None) -> str|None`

- [ ] **Step 1: Write failing tests** with `subprocess.run` patched:
  - `test_locate_prefers_configured_then_localappdata` (use temp files and patch `LOCALAPPDATA`)
  - `test_locate_missing_raises_portuguese_error`
  - `test_run_json_parses_last_json_line` (stdout `"progress...\n{\"ok\": true, \"presets\": []}\n"`)
  - `test_run_json_ok_false_raises_with_error_text`
  - `test_run_json_timeout_raises` (`subprocess.TimeoutExpired`)
  - `test_args_are_a_list_and_no_shell` (assert `shell` not truthy and first arg is the located path)
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run → PASS. Smoke-test against the real install: `.venv/Scripts/python.exe -c "from tools.strata_backend import cli; print(cli.presets(), cli.running())"` → `[] []`.
- [ ] **Step 5:** Commit `feat(strata): CLI wrapper with JSON output`.

### Task 3: Strata chat client

**Files:**
- Create: `tools/strata_backend/client.py`
- Modify: `tools/llamacpp_backend/model_library.py` (extract `thinking_from_template(template: str) -> dict` returning `thinking_values, thinking_default, thinking_toggle`, and use it in `metadata`)
- Test: `tests/test_strata_client.py`

**Interfaces:**
- Consumes: `LlamaCppClient` (`tools/llamacpp_backend/provider_client.py`), `normalized_http_stream`
- Produces, in `tools/strata_backend/client.py`:
  - `LLAMA_ONLY_FIELDS = ('cache_prompt', 'reasoning_format', 'reasoning_budget_tokens', 'timings_per_token')`
  - `descriptor(url: str, props: dict, models: dict) -> dict`: a runtime descriptor shaped like the llama.cpp one. It sets `url`, `aliases` = `{props['model_alias'], *aliases from /v1/models}`, `server_alias = props['model_alias']`, `context = props['default_generation_settings']['n_ctx']`, `draft_tokens = 0`, thinking fields from `thinking_from_template(props.get('chat_template',''))`, `thinking_verified = True`, `vision_verified = props['modalities']['vision']`, and `family = 'strata'`
  - `class StrataClient(LlamaCppClient)`: `__init__(url, runtime, api_key=None, timeout=120, **kwargs)` adds `Authorization: Bearer <key>` when a key is set. `build_request` calls super, then removes `LLAMA_ONLY_FIELDS`. `show(model)` checks `/props` `model_alias == runtime['server_alias']` and reports capabilities from `chat_template_caps.supports_tools`.

- [ ] **Step 1: Write failing tests:**
  - `test_build_request_drops_llama_only_fields`: with a descriptor from fixture props (`n_ctx` 131072, template containing `enable_thinking`), `think=True`, `stream=True` → none of `LLAMA_ONLY_FIELDS` are in the body; `chat_template_kwargs == {'enable_thinking': True}`; `stream_options == {'include_usage': True}`.
  - `test_authorization_header_sent_when_key_set`: `httpx.MockTransport` records the headers of a POST to `v1/chat/completions`.
  - `test_streaming_reuses_openai_stream`: a MockTransport SSE response with `reasoning_content` then `content` deltas and a usage chunk → yields chunks whose final `context_window == 131072`.
  - `test_refuses_non_loopback_url` (inherits the base check): `http://10.0.0.5:8080` → `ValueError`.
  - `test_thinking_from_template_matches_previous_metadata` (regression for the extraction).
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the new tests, plus `tests/test_model_library.py tests/test_llamacpp_thinking.py` → PASS.
- [ ] **Step 5:** Commit `feat(strata): OpenAI-compatible chat client`.

### Task 4: Strata lifecycle and factory

**Files:**
- Create: `tools/strata_backend/lifecycle.py`, `tools/strata_backend/factory.py`
- Test: `tests/test_strata_lifecycle.py`

**Interfaces:**
- Consumes: `cli.running/show_key/run_json`, `client.descriptor/StrataClient`, `inference_backend.load_config`
- Produces, in `lifecycle.py`:
  - `class Lifecycle`: `__init__(config_reader=inference_backend.load_config, http=httpx, clock=time)`
  - `connection(check=lambda: None, start_timeout=900) -> dict`: returns `{'url', 'api_key', 'props', 'models', 'started_by_verna'}`. Order: the manual `strata.url` (with its `api_key`) if set → a running row matching `launch-<slug(preset)>`, or the first running row with `state == 'ready'` when no preset is set → otherwise, if a preset is set, run `['launch','--preset',preset,'--no-tui','--yes']` (timeout `start_timeout`) and poll `GET {url}/v1/models` every 1 s until it lists a model, calling `check()` each loop (cancel/deadline) → otherwise raise `StrataError('Strata não está rodando. Inicie um modelo no app Strata ou escolha um preset nas Configurações.')`. The URL must be loopback. Results are cached until `invalidate()`.
  - `invalidate() -> None`
  - `stop_if_ours() -> None`: runs `['launch','--stop','--preset',preset]` only when the cached connection has `started_by_verna`
  - `state() -> dict`: `{'state': 'stopped'|'starting'|'ready'|'error', 'url', 'started_by_verna', 'model', 'error'}` for the UI
- Produces, in `factory.py` (same surface as the llama.cpp factory): `create_client(timeout, client_kwargs=None)` returns a `StrataManagedClient` with `chat/show/embed/generate`, `cancelled` event, `_client.close()`, and `config` (the dict `MeasuredClient` reads). Also `metadata(model=None)` (shape identical to llama's: `thinking_values, thinking_default, context, provider='strata', draft_tokens=0, model, model_path, transport='strata', generation`), `runtime_loaded()`, `runtime_settings()` (`lifecycle.state()` plus `{'backend': 'strata'}`), `unload_model()` (= `stop_if_ours`, then `invalidate`), and `shutdown()` (closes clients, then `stop_if_ours`; registered with `atexit`). `embed()` delegates to the llama.cpp `ManagedClient.embed` path. Before any connection exists, `metadata()` returns `context` 32768 and `thinking_values [False, True]`, so prompt budgeting works before the first start.

- [ ] **Step 1: Write failing tests** (patch `cli.*`; HTTP via `httpx.MockTransport`):
  - `test_connects_to_running_preset_without_launching`
  - `test_launches_preset_when_not_running_and_marks_ours`
  - `test_no_preset_and_nothing_running_raises_clear_error` (asserts the exact message)
  - `test_stop_if_ours_leaves_foreign_instance` (connected to an already-running instance → `stop_if_ours` issues no `launch --stop`)
  - `test_stop_if_ours_stops_instance_we_started`
  - `test_cancel_during_start_stops_waiting` (`check` raises `TimeoutError` on the 2nd poll → propagates)
  - `test_401_rereads_key_once` (first chat → 401, `show_key` returns a new key, retry succeeds; a second 401 raises)
  - `test_manual_url_must_be_loopback`
  - `test_metadata_before_connection_uses_safe_defaults`
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat(strata): preset lifecycle and backend factory`.

### Task 5: Switching backends + bridge API

**Files:**
- Modify: `tools/inference_backend.py` (add `switch`), `App/engine.py` (bridge methods), `App/runtime_services.py` (report a `strata` status when that backend is active)
- Test: `tests/test_inference_backend.py` (add), `tests/test_engine.py` (add)

**Interfaces:**
- `inference_backend.switch(backend: str, preset: str|None = None) -> dict`: validates `backend in ('llamacpp','strata')`. Raises `RuntimeError('Aguarde a geração terminar antes de trocar o backend.')` if a llama.cpp or Strata client is mid-generation. Moving to strata calls llama `unload_model()`; moving to llamacpp calls Strata `unload_model()`. Saves the config, invalidates the Strata lifecycle, and returns `{'backend', 'preset'}`.
- `VernaEngine` methods (pywebview API, all returning `{'ok': bool, ...}` or `{'ok': False, 'error': str}`):
  - `obter_backend()` → `{'ok', 'backend', 'strata': {'preset', 'url', 'installed': bool, 'state': lifecycle.state()}}`
  - `listar_presets_strata()` → `{'ok', 'presets': [{'name','model','context','tuned'}]}` (from `cli.presets()`; `tuned` = `is_tuned` when present)
  - `definir_backend(backend, preset=None)` → holds `_envio_lock` (non-blocking, like `salvar_configuracao_modelo`), calls `switch`, and resets `core._json_tool_mode/_native_safe_mode/_observacao_tokens` for all cores, as model selection does

- [ ] **Step 1: Write failing tests:**
  - `test_switch_to_strata_unloads_llama_and_saves`
  - `test_switch_to_llamacpp_stops_only_our_strata`
  - `test_switch_refused_while_generating`
  - `test_switch_rejects_unknown_backend`
  - `test_engine_definir_backend_refuses_when_send_lock_held`
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the new tests, plus `tests/test_engine.py tests/test_local_host.py` → PASS.
- [ ] **Step 5:** Commit `feat(inference): switch between llama.cpp and Strata`.

### Task 6: Updaters

**Files:**
- Create: `tools/backend_updates.py`
- Modify: `App/engine.py` (bridge methods)
- Test: `tests/test_backend_updates.py`

**Interfaces:**
- In `tools/backend_updates.py`:
  - `llamacpp_installed(executable: str) -> dict`: runs `[executable, '--version']` (timeout 20) and parses `build (\d+), commit (\w+)` → `{'build': int, 'commit': str}`
  - `llamacpp_latest(http=httpx) -> dict`: `{'build': int, 'tag': str, 'asset': str, 'url': str, 'size': int, 'sha256': str}`, using the Global Constraints rule
  - `llamacpp_install(release: dict, runtime_root: Path, progress: Callable[[str], None], http=httpx) -> dict`: streams to `runtime_root/.download-b<N>.zip`, verifies the sha256, extracts to `runtime_root/llamacpp-rocm-b<N>/`, and locates `llama-server.exe` and `ggml-hip.dll` with `rglob`. It test-starts the new build with `llamacpp_installed(new_exe)`, which must report `build == N`, then calls `tools.llamacpp_backend.factory.update_settings({'executable': ..., 'backend': ..., 'load': False})`. On any failure it removes the new folder and zip, leaves the config untouched, and re-raises. Returns `{'build', 'executable', 'backend'}`.
  - `llamacpp_builds(runtime_root: Path) -> list[dict]`: installed `llamacpp-rocm-b*` folders with a `llama-server.exe` (for "Voltar para build X")
  - `strata_check(configured=None) -> dict`: `cli.run_json(['update','--check'], 120)`, reduced to `{'engine': {'installed','offered','status'}, 'control': {...}}`
  - `strata_install(progress, configured=None) -> dict`: runs `['update','--yes','--stop-model','--start-again','--output','jsonl']` through a `Popen` variant in `cli` (add `cli.stream_jsonl(args, timeout, on_line, configured=None) -> dict`, which returns the last object), with timeout 1800, then invalidates the Strata lifecycle
  - `class UpdateJobs`: a single background worker. `start(kind: str, busy: Callable[[], bool]) -> dict` handles `kind in ('llamacpp','strata','llamacpp-rollback:<build>')`, refusing with `'Aguarde a geração terminar antes de atualizar.'` when `busy()`, and `'Já existe uma atualização em andamento.'` when one is running. `status() -> dict` returns `{'kind','state': 'idle'|'running'|'done'|'error','lines': list[str] (last 50),'result','error'}`.
- `VernaEngine` methods: `verificar_atualizacoes()` → `{'ok', 'llamacpp': {'installed','latest','builds'}, 'strata': strata_check() or {'error'}}` (each side catches its own errors). `iniciar_atualizacao(kind)` → `UpdateJobs.start(kind, busy=lambda: self._envio_lock.locked())`. `status_atualizacao()` → `UpdateJobs.status()`.

- [ ] **Step 1: Write failing tests** (HTTP via MockTransport serving a JSON release list plus a zip built in-test containing a fake `llama-server.exe` and `hip/ggml-hip.dll`; `subprocess.run` patched for `--version`):
  - `test_latest_picks_highest_b_tag_and_win_rocm_asset` (the list includes `v1.0.0`, `b12635` and `b12638`, plus `win-vulkan` and `win-rocm` assets → `b12638` and the rocm asset)
  - `test_install_extracts_tests_and_switches_config`
  - `test_digest_mismatch_keeps_config`
  - `test_failed_test_start_keeps_config`
  - `test_update_refused_while_generating`
  - `test_second_job_refused_while_running`
  - `test_strata_check_reduces_cli_payload` (using the real `update --check` JSON captured during recon as a fixture)
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run → PASS. Live read-only smoke test: `python -c "from tools import backend_updates as b; print(b.llamacpp_latest())"`.
- [ ] **Step 5:** Commit `feat(updates): llama.cpp and Strata updaters`.

### Task 7: Settings UI

**Files:**
- Create: `App/ui/backend-settings.js`, `App/ui/backend-settings.css`
- Modify: `App/ui/index.html` (backend selector block at the top of `.runtime-card`, a new `Atualizações` card and nav button `data-settings-target="updatesTitle"`, script/link tags), `App/ui/runtime-settings.js` (expose `window.vernaRuntimeSettings.setBackend(name)` to hide/show the llama-only parts), `App/ui/redesign.js:156` (backend label from `status_inferencia().backend`)
- Test: `tests/test_frontend_quality.py` (add tests; extend the mock bridge with `obter_backend`, `listar_presets_strata`, `definir_backend`, `verificar_atualizacoes`, `iniciar_atualizacao`, `status_atualizacao`)

**Behaviour:**
- Backend: a two-option segmented radio group (`name="inferenceBackend"`, values `llamacpp`/`strata`). Choosing Strata shows a `#strataPreset` select (filled from `listar_presets_strata`, plus an "Atualizar lista" button), a status line, and, when the list is empty, the hint "Nenhum preset salvo. Termine a configuração no app Strata." Changing either calls `definir_backend` and shows errors in the runtime card's existing `#runtimeStatus`. With Strata active, `#localModelSelect`'s picker, `#runtimeHardware`, `#runtimeLaunch` and the Carregamento/Geração tabs are hidden; Arquivos e servidor stays.
- Updates card: one row each for llama.cpp and Strata, showing the installed version, latest/status, `Verificar` and `Atualizar` buttons, and for llama.cpp a `Voltar para build` select when older builds exist. While a job runs, poll `status_atualizacao` every 1 s, show the last line, and disable both `Atualizar` buttons. On `done`, re-run `verificar_atualizacoes`.

- [ ] **Step 1: Write failing Playwright tests:**
  - `test_backend_switch_to_strata_hides_llama_controls_and_calls_bridge`
  - `test_strata_without_presets_shows_setup_hint`
  - `test_update_card_shows_versions_and_runs_job_until_done`
  - `test_update_buttons_disabled_while_job_runs`
- [ ] **Step 2:** Run `.venv/Scripts/python.exe -m pytest tests/test_frontend_quality.py -q -k "backend or update"` → FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the whole `tests/test_frontend_quality.py` → PASS.
- [ ] **Step 5:** Commit `feat(ui): backend selector and updates card`.

### Task 8: End-to-end verification

- [ ] **Step 1:** Full suite: `.venv/Scripts/python.exe -m pytest tests -q` → same pass/fail set as before the branch, plus the new tests.
- [ ] **Step 2:** Strata, live without a GPU model: start `strata serve --engine mock --port 18600` in the background, set `config/inference.json` to `{"backend":"strata","strata":{"url":"http://127.0.0.1:18600"}}` in a temp config (`VERNA_INFERENCE_CONFIG`), and run one `inference_client().chat(stream=True)` request → streamed text arrives. Stop the mock.
- [ ] **Step 3:** llama.cpp update, live check only: `verificar_atualizacoes()` returns installed `12623` and a latest `b<N>` ≥ 12638. Do not install without Hiro's OK; the download is ~285 MB.
- [ ] **Step 4:** Launch the app (`run` skill) and confirm the Settings screens render with real data.
