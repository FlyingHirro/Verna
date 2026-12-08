---
description: Use when Hiro asks about or changes Verna itself: its source, setup, validation, models and inference settings, data paths, projects, CLI, panels or desktop UI.
when: verna.md, codigo da verna, configuracoes, settings, gguf, trocar modelo, llama, llama.cpp, strata, contexto do modelo, cli, terminal da verna, painel, desfazer, projeto da verna, dados da verna, source map
---
# Verna application

## Verna application: development and source map

Windows desktop: Python 3.14, pywebview, local HTML/CSS/JS, SQLite and standalone
llama.cpp/GGUF. Chat, vision and embeddings use the local backend. Older
Ollama manuals are historical; the core does not require a cloud inference account.

From the application folder in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe App\verna_ui_bridge.py
# Validation (the full suite: always the parallel runner, ~1 minute instead of ~6 serially):
.\.venv\Scripts\python.exe bin\parallel_tests.py
.\.venv\Scripts\python.exe bin\parallel_tests.py test_engine test_tui_chat   # only some modules
.\.venv\Scripts\python.exe -m compileall -q App tools tests
.\.venv\Scripts\python.exe -m pip check
```

Do not recreate existing environments unnecessarily. Frontend tests need Chromium.
On Linux the same commands use `.venv/bin/python` and `/` paths. Never write your own parallel test runner.
Native code, schemas and UI require restart. This UTF-8 guide is loaded from the
absolute application path by App/harness.py, independent of project/cwd; missing,
empty, unreadable or oversized guides fail explicitly (maximum 40000 characters).
Every turn rereads it. Only
system-role entries merge for wire templates; references/memory/results stay data.
Keep this guide compact to leave context room for task history and tool results.

| Concern | Owning source |
|---|---|
| Personality/loop/project injection | App/verna_core.py |
| Core mixins: budget/delivery/task state/parsing | App/core_context_budget.py, core_delivery.py, core_task_state.py, core_response_parsing.py |
| Prompt/turn/stream | App/harness.py, App/runtime_harness.py |
| Context/continuity | App/prompt_context.py, App/context_compaction.py, App/task_checkpoint.py |
| Desktop | App/verna_ui_bridge.py, App/ui_session.py, App/runtime_services.py, App/ui/ |
| Project/queue/routine/artifact | App/workspace_features.py, tools/workspace_store.py |
| Discovery/protocol/results | tools/registry.py, tool_catalog.py, tool_protocol.py, tool_result.py |
| Audit/verification/cancel | tools/action_log.py, verification.py, execution_control.py |
| Files | tools/file_ops.py, text_reader.py, file_editing.py, repository_search.py |
| Inference | tools/llamacpp_backend/, model_config.py, inference_telemetry.py, inference_metrics.py |
| Browser/vision | tools/browser.py, browser_vision.py, vision_support.py |
| Memory/history | tools/memory.py, conversation_store.py |
| Skills/tools | tools/skills.py, skills/, tools/generated_tool_support.py, tools/generated/ |
| Discord/Android | App/discord_service.py, App/mobile_server.py, App/ui/mobile.js, android/ |
| CLI | App/verna_cli.py, App/cli/, App/tui/, App/engine.py, App/local_host.py, App/cli_sessions.py, bin/verna.cmd |
| Tests/evaluations | tests/, experiments/, ignored output/ |

Unprefixed filenames in a source row share its directory. Simulated transports do
not prove real-model quality/external effects. Real reports need suite/revision,
model, settings, repeats, traces/postconditions and real/simulated status; never
compare changed suites/prompts as identical controls. Old counts are dated.

## Models, data, desktop and integrations

Settings selects GGUFs recursively and exposes context, GPU/KV cache, generation,
projector, embeddings and draft/MTP. Discovery reads metadata; runtime compatibility
still needs loading. Switching is blocked during generation; failed Apply/save
preserves the old selection. Settings persist per model. Draft tokens=0 disables
speculation; main-GGUF MTP and a separate compatible draft differ. New models
normally start with up to 32768 context and no draft/MTP; inspect backend bounds.
Chat budgets use the configured context capped by the selected GGUF limit.
Live compaction fires when the projected prompt (history, handoff blocks, tool
schemas and template overhead) reaches 80% of the window (COMPACT_TRIGGER);
the untaken share stays free for generation. Keep tool call/result groups
together. Prompt
accounting uses a calibrated estimate, including an image allowance. If the
essential prompt leaves too little room, increase context in model settings.

Config is ignored config/llamacpp.json, migrated from .runtime/llamacpp.json;
VERNA_LLAMACPP_CONFIG overrides it. Runtime/models normally use
%LOCALAPPDATA%\Verna\runtime and models. Internal aliases local-chat/local-embeddings
come from tools/model_config.py, overridden by VERNA_MODEL/VERNA_VISION_MODEL/
VERNA_EMBED_MODEL; users need not match aliases to GGUF filenames. Vision needs a
compatible projector; <model-name>-mmproj.gguf or a sole projector can be detected,
with UI override. Embeddings normally run independently on CPU. Reindex memory
after encoder changes; incompatible vector identities must not be compared.
Thinking follows the template; retain user settings through recovery. Native
reasoning streams separately; fixes live in chat_templates.py. Provider schema
simplification must retain full original validation before dispatch.

VERNA_DATA_DIR defaults to %USERPROFILE%\.verna. workspace.sqlite3 stores projects,
chat links, tasks, summaries, routines, artifacts/preferences; first migration backs
up .pre-v1.bak. Check memory/conversation modules for their separate paths.
actions.sqlite3 audits calls; telemetry's historical ollama-requests.sqlite3 name
does not imply Ollama. Never commit databases, caches, local configs, secrets or
private chat exports; references/instructions must not contain tokens. Results use
{result_version:1,ok,status,data,error}; normalize legacy values with tool_result.

Projects store folder/instructions/references; Move conversation assigns them,
new chats inherit selection and archive preserves records. Every desktop message
creates a task. Main requests/routines share a serial queue.
Restart marks unfinished runs interrupted; resume never replays actions and source
tests must be current. Artifacts allow previews/open/reveal (20 MB); PDFs paginate,
HTML isolates scripts/network/bridge. Chip removal does not delete imported files.

Terminal CLI (`verna`, bin\verna.cmd; PATH via `--install-path`): one process owns
the engine/GPU and serves a loopback host (token, cli-host.json); others attach.
`verna` attaches to the desktop if open, else runs a headless engine and hosts it;
on loss, attached terminals fail over. Its cwd is the session folder, stored per
conversation it creates; tools run there (or in the enclosing project's folder).
Interactive `verna` is the full-screen TUI (Textual), the only interactive mode
(no textual installed = error, install requirements): home screen, chat, side panel
(Ctrl+B), Tab cycles modes Chat/Auto/Plan only when the prompt box is empty (it completes
the slash-command autofill while you are typing one; Plan = read-only for that turn only;
session permission unchanged), Ctrl+P palette, /changes and /undo through the local host, themes
(/theme); `/restart` exits with App.tui.RESTART_EXIT_CODE (82) after the session/connection close and verna_cli relaunches this process with the same arguments, which is how native code changes take effect; `-p` is unchanged.
Resuming never rebinds: a chat bound elsewhere runs in its own folder (the CLI
says so), a desktop chat stays unbound. Trusted project treats the session folder
as trusted, except a drive root, home or its ancestors, and Windows system folders
(= Ask). Permission level is per session (--permission, /permissions); the global
setting is untouched. Headless runs chat only: no routines, triggers, reminders,
Discord, voice or mobile; an owning terminal logs engine output to
DATA_DIR/cli-logs. While a terminal owns the model the desktop yields with a
notice: no model loads or turns; task resumes are refused and routines marked missed;
backend switches and Strata updates are refused too. With Strata as the backend, `/model`,
`/model unload` and `--model` list/pick Strata presets (as Settings does) and stop
only a Verna-started instance; they never load a llama.cpp GGUF.
Known limitation: cancelling is per conversation in the engine, so one terminal
disconnecting or cancelling can also cancel another terminal's (or the desktop's)
queued turn in the same conversation; per-request cancel targeting is deferred.

The right contextual panel shows one tab at a time: File, Plan, Changes, Browser,
Activity or Inference. App/contextual_activity.py projects conversation-scoped
audit records through workspace(context_activity); App/ui/context-activity.js
renders declared plan steps, file operations/returned diffs and last observed
browser tabs. Opening/selecting records executes no tools. Browser observations
are historical, not a live session probe; dry runs/failures retain their labels.
Missing diffs are explicit. Data reloads from the audit after restart, updates
while visible, paginates older records and rejects replies from a previous chat.
Changes lets the desktop user select a finished task and individual files, then
confirm restoration. Originals are stored in the local workspace database before
eligible file_ops write/append/edit/file deletion or write_file calls. The panel
preserves conflicts with later changes and reports the result per file. Limits
are 10 MB per file and 100 MB of originals per task. Folder operations, links,
move/rename, changes made by commands, and historical calls without originals
are outside this feature. Undo restores file contents and existence. The original
permission metadata, created parent folders and external effects are outside its
scope. The model cannot run the desktop undo action. Removing the corresponding
conversation or task removes its undo records.

Enter sends, Shift+Enter adds newline; drop/paste/+ imports up to 25 MB/file. Screen
capture previews before explicit attachment. @ selects tools for one request and
activates skills until released (chip ✕, /skill off); typed text can suggest a skill;
UI vendors are local. Post-edit checks (file edits report only new errors) use Ruff for Python
(requirements.txt), pyright only when Ruff is missing, else report 'unavailable'. Interrupt/Ctrl+S saves partial text, discards incomplete calls
and cancels accepted unexecuted calls, without undoing effects. Next generation
waits for transport cleanup. Context meters use server counts, retaining the last
measurement if absent. Voice records up to two minutes, transcribes locally with
faster-whisper/CPU, and permits review before send. Listen starts installed-voice
TTS (English preferred, no translation); no continuous listening/automatic TTS.
Routines (once/interval/weekly) need the app open/minimized, flag missed runs for
explicit recovery and have no Windows startup service. Timezone is America/Cuiaba
(VERNA_TIMEZONE). Personal memory is global, editable/deletable and paginated.
