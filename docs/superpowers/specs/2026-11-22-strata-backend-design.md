# Strata as a second inference backend — design

Date: 2026-11-22 · Status: approved

## Intent

Hiro installed Strata (desktop 0.2.20, control/engine 0.1.66, HIP engine for gfx1200 / RX 9060 XT) and wants
Verna to be able to use it **instead of** llama.cpp for chat, chosen in Settings, **without removing llama.cpp**.
The reason is **speed**: Strata's per-model tuning, drafters (MTP / DFlash2) and expert placement are faster
than what Verna's hand-launched `llama-server` gets. Settings should also offer a convenient way to **update
both backends**.

## Goals

- A backend selector in Settings → Modelo e inferência: **llama.cpp** (today's behaviour) or **Strata**.
- With Strata selected, chat (including tools, thinking, streaming, JSON/schema output, images where the model
  supports them) goes to Strata's OpenAI-compatible server.
- Verna uses a **saved Strata preset** for model/tuning. If Strata is already serving, Verna connects; if not, Verna
  starts the chosen preset in the background on first need, and stops it on exit **only if Verna started it**.
- An **Updates** area in Settings with one card per backend: installed version, "Verificar", "Atualizar",
  progress and result.

## Non-goals

- Re-implementing Strata's model setup, download, tuning or preset editing inside Verna. That stays in the Strata
  app / `strata launch`. Verna only lists and picks presets.
- Moving embeddings to Strata. Embeddings keep using the llama.cpp embedding runtime regardless of the selector
  (so llama.cpp must stay configured even when Strata is chosen).
- Updating the Strata **desktop app** (it has its own updater). Verna updates Strata's engine + control only.
- Remote Strata servers. Loopback only, same as llama.cpp today.

## Anti-goals (failure even if it "works")

- Silently falling back to llama.cpp (a different model) when Strata is selected but unavailable. Show a clear
  error instead.
- Running the llama.cpp chat runtime and a Strata model on the GPU at the same time (16 GB card — both would
  thrash or OOM). Switching backends releases the other one first.
- Stopping a Strata instance Verna did not start (e.g. one Hiro launched from the Strata app).
- An update that leaves Verna with no working llama.cpp: the previous build must stay on disk and be selectable.

## Constraints and facts found

- All chat traffic enters through `tools/inference_support.inference_client()` →
  `tools.llamacpp_backend.factory.create_client()` → `ManagedClient`. About 10 call sites import
  `tools.llamacpp_backend.factory` directly (`App/engine.py`, `App/verna_core.py`, `App/verna_ui_bridge.py`,
  `App/runtime_services.py`, `App/local_host.py`, `App/core_context_budget.py`, `tools/inference_metrics.py`,
  `tools/inference_support.py`), and `'llamacpp'` is hardcoded as the backend name in status/telemetry.
- Strata CLI: `C:\Users\gcr_1\AppData\Local\Programs\Strata\control\bin\strata.cmd`. Read-only JSON commands work:
  `launch --list-presets --output json`, `launch --status --output json`, `update --check --output json`.
  Lifecycle: `launch --preset NAME --no-tui --yes [--output json]`, `launch --stop --preset NAME`,
  `launch --show-key`. Update: `update --yes --stop-model --start-again --output jsonl`.
- Strata's server (`serve/server.py`) exposes `/v1/chat/completions` (tools, `response_format` incl. `json_schema`,
  `stream_options`, `reasoning_content`, `chat_template_kwargs`/`enable_thinking`, `reasoning_effort`, images),
  `/props`, `/slots` (read), `/v1/status`, `/load`, `/unload`, Bearer auth.
  It does **not** support llama.cpp's `cache_prompt`, `/slots/0?action=save|restore`, `--slot-save-path`.
- Strata has **no presets yet** on this PC (first model still downloading; setup not finished in the app).
- Current llama.cpp: `C:\Users\gcr_1\AppData\Local\Verna\runtime\llamacpp-rocm-b12623\llama-server.exe`
  (`--version` → `build 12623, commit e6d624b9a`), GPU backend at `...\hip\ggml-hip.dll`, ROCm DLLs bundled.
  Previous build `llamacpp-rocm-b12556` is still there. No update code exists in the repo.
- Settings UI is in Portuguese (`App/ui/index.html`, `App/ui/runtime-settings.js`).

## Approaches considered

| | What | Trade-off |
|---|---|---|
| A | Connect only: Verna talks to a Strata server Hiro starts himself | Least code; chat fails if he forgets to start Strata |
| B | Verna fully drives Strata with Verna's own model list and settings | Seamless, but re-passes every tuning knob and loses Strata's tuned presets — works against speed |
| **C (chosen)** | **Pick a Strata preset; connect if serving, otherwise launch it in the background** | Keeps Strata's tuned speed, no manual start; a bit more lifecycle code than A |

Hiro picked **C**.

## Design

### 1. Backend selection

- New file `config/inference.json` (override env `VERNA_INFERENCE_CONFIG`, mirroring `VERNA_LLAMACPP_CONFIG`):
  ```json
  {"backend": "llamacpp", "strata": {"preset": null, "cli": null}}
  ```
  `cli` null = auto-detect `%LOCALAPPDATA%\Programs\Strata\control\bin\strata.cmd`, then `strata` on PATH.
  Missing file = `llamacpp`, so nothing changes for existing installs.
- New module `tools/inference_backend.py` — the one dispatcher. It exposes the surface the app already uses:
  `create_client`, `metadata`, `runtime_loaded`, `runtime_settings`, `unload_model`, `shutdown`, `name()`,
  and `switch(backend)`. Call sites listed above import from here instead of `tools.llamacpp_backend.factory`
  for chat concerns. llama.cpp-only operations (GGUF selection, runtime sliders, file pickers, embeddings)
  keep calling the llama.cpp factory directly.
- `switch()` refuses while a generation is running (same rule as `_idle()` today), unloads the llama.cpp chat
  runtime when moving to Strata, and stops a Verna-started Strata instance when moving to llama.cpp.
- Telemetry/status report the active backend name (`'llamacpp'` or `'strata'`) instead of the hardcoded string.

### 2. Strata backend package `tools/strata_backend/`

- `cli.py` — locate `strata.cmd`, run it with `--output json` via `subprocess` (argument list, never a shell
  string), parse the JSON, time-bound every call, surface `error` text from `{"ok": false}`.
- `lifecycle.py` — owns "is Strata serving, and who started it":
  - `ensure_running(preset)`: `launch --status` → if an instance for the preset (or any instance, when no preset
    is set) is running, use its address/key. Otherwise, if a preset is set, run `launch --preset NAME --no-tui --yes`
    and wait until `/v1/models` (or `/props`) answers, recording `started_by_verna = True`. No preset and nothing
    running → error "Strata não está rodando. Inicie um modelo no app Strata ou escolha um preset."
  - Start can take minutes (engine load); the first message shows "Iniciando Strata…" in the existing runtime
    state indicator and honours the request's cancel/deadline.
  - `stop_if_ours()`: on Verna exit (`atexit`, `engine.stop`) and on switching to llama.cpp, run
    `launch --stop --preset NAME` only when `started_by_verna`.
  - The API key comes from `launch --status`/`--show-key`; it's kept in memory only, never written to Verna's config.
- `client.py` — `StrataClient`, same interface as `LlamaCppClient` (`chat`, `show`, `close`, context manager).
  Request body building is shared with `provider_client.build_request` (factor the common part out); the Strata
  variant drops llama.cpp-only fields (`cache_prompt`, `reasoning_format`, `reasoning_budget_tokens`,
  `timings_per_token`, `repeat_last_n` unless Strata accepts it), adds `Authorization: Bearer`, and maps thinking
  to `chat_template_kwargs.enable_thinking` / `reasoning_effort`. Streaming reuses
  `openai_stream.normalized_http_stream` unchanged.
- `factory.py` — Strata's implementation of the dispatcher surface. `metadata()` reads model name, context
  window and thinking support from Strata's `/props` / `/v1/status`. `create_client()` returns a scoped client
  with the same cancel semantics as `ManagedClient`; `embed()` delegates to the llama.cpp embedding runtime.
- Prompt snapshots (`prompt_cache.py`) are skipped for Strata. Prefix warm-up keeps working (plain chat request).

### 3. Settings UI

In **Modelo e inferência**, above the model picker:

```
Backend   ( • llama.cpp )  (   Strata   )

[Strata selected]
Preset do Strata   [ Qwen Flash 128K  ▾ ]  [Atualizar lista]
Status: rodando em 127.0.0.1:8080 · iniciado pelo Verna
(no presets) → "Nenhum preset salvo. Termine a configuração no app Strata."
```

With Strata selected, the llama.cpp-only parts (GGUF picker, Carregamento/Geração sliders, launch plan) are
hidden or collapsed. The **Arquivos e servidor** tab stays reachable, because embeddings still use it.

New **Atualizações** card in Settings (own nav entry):

```
llama.cpp      build 12623 (ROCm)        [Verificar]  [Atualizar]
               Última: build 12701 disponível
Strata         engine 0.1.66 · control 0.1.66   [Verificar]  [Atualizar]
               Em dia
```

- Buttons disabled while a reply is being generated. Updates run in the background, and the card shows progress
  and the final result/error. Only one update runs at a time.

### 4. Updating llama.cpp

- Installed version: parse `llama-server.exe --version` (`build N, commit H`).
- Check: GitHub Releases API for `ggml-org/llama.cpp` (latest release), and pick the Windows HIP asset.
- Update: download to a temp file, verify size (and SHA-256 when published), extract to a new sibling folder
  `%LOCALAPPDATA%\Verna\runtime\llamacpp-rocm-b<N>`, **test-start** it (`--version`, then a short
  `llama-server` start with the current model, or `--list-devices` when no model is set), and only then point
  `executable`/`backend` in `config/llamacpp.json` at it. This goes through the existing transactional
  `update_settings`, so a loaded runtime restarts cleanly.
- Old build folders are kept. The card offers "Voltar para build X" when a previous folder exists.

### 5. Updating Strata

- Check: `strata update --check --output json` → show `engine.installed/offered`, `control.installed/offered`, `status`.
- Update: `strata update --yes --stop-model --start-again --output jsonl` (engine + control; the app installer is
  only fetched with `--app`, which we don't pass), streaming JSONL lines into the progress text. Strata does its own signature check, test start and rollback.
  If Verna started the instance, `--start-again` brings it back.

## Decisions I made (correct any)

- Embeddings always stay on llama.cpp.
- No silent fallback from Strata to llama.cpp; a clear error instead.
- Strata desktop-app updates are left to the Strata app.
- New UI strings in Portuguese, to match the existing Settings page.
- Backend choice lives in a new `config/inference.json`, not inside `llamacpp.json`.

## Left to the builder

- The exact Strata `/props` / `/v1/status` fields for model name, context and thinking capability (read them from
  a live server once a preset exists, or from `serve/server.py`).
- Which extra sampling fields Strata accepts, and whether to drop or pass the rest.
- Test strategy: Strata ships `strata serve --engine mock` (no GPU, no model) — use it for client/lifecycle tests;
  mock GitHub responses for the llama.cpp updater.

## Answered

1. The llama.cpp ROCm build comes from the **official `ggml-org/llama.cpp` releases**. The updater uses
   `https://api.github.com/repos/ggml-org/llama.cpp/releases/latest` and the Windows HIP asset
   (`llama-b<N>-bin-win-hip-radeon-x64.zip`, matched by pattern `win-hip.*x64\.zip`).
