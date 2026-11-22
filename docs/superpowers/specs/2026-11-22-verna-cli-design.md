# Verna CLI — design

Date: 2026-11-22 · Status: approved by Hiro (2026-11-22)

## Intent

Hiro wants a terminal interface for Verna that works the way Claude Code and
Codex CLI do: open any folder in a terminal, type `verna`, and an interactive
terminal chat starts with that folder as the working directory. It must cover
what the desktop app offers for chat work — model selection, reasoning
effort, skills, tools, approvals, resuming chats — and it must work **while the
desktop app is open**.

The model is local (llama.cpp/GGUF on this PC). Nothing in this design adds a
cloud service or a second inference stack.

## Goals

1. `verna` is on the user PATH and runs from any shell (Windows Terminal,
   PowerShell, cmd, VS Code terminal). The current directory becomes the
   session's working folder.
2. Works whether or not the desktop app is running, without fighting over the
   GPU (see Approach).
3. Feature parity with Claude Code / Codex where it maps onto Verna: streaming
   answers, visible thinking, tool-call activity, inline approvals, model
   switching, reasoning effort, skills, @-mentions, chat resume per folder,
   autonomous tasks, non-interactive print mode for scripts and pipes.
4. Shares Verna's existing data: CLI chats are ordinary Verna conversations,
   visible in the desktop app, using the same memory, skills, permissions and
   action log.

## Non-goals

- A full-screen TUI framework (Textual-style panes). The CLI is an inline
  REPL like Claude Code: output scrolls in the terminal's normal scrollback,
  input and status sit at the bottom.
- Making the desktop app attach to a CLI-owned engine (see Known limitation).
- Voice, screen capture, mobile pairing, Discord, routines management, the
  memory/learning editors, model *file* configuration (llama-server path,
  backend DLL, GPU layers…). Those stay in the desktop Settings.
- macOS/Linux support. Windows only, like the rest of Verna.
- A second implementation of the agent loop. The CLI never runs its own copy
  of the turn logic; it uses `VernaCore` through the engine.

## Anti-goals (would be a failure even if it technically works)

- The CLI and the desktop app both trying to load the model, or a CLI answer
  breaking because the desktop switched/unloaded the model underneath it.
- Approvals for a CLI request popping up in the desktop window (or vice versa),
  or a CLI request silently running with wider permissions than Hiro chose.
- Tools from a CLI session running in the wrong folder.
- The local connection being reachable from the network or from a web page.

## Constraints found in the code

- Only one process can own the llama.cpp runtime:
  `tools/llamacpp_backend/runtime_supervisor.py` takes a file lock
  (`runtime-owner.lock`) and fails with "Another runtime controller owns the
  GPU slot".
- `VernaCore` (`App/verna_core.py`) is UI-independent. The desktop `Api`
  (`App/verna_ui_bridge.py` + `App/workspace_features.py`) owns the per-
  conversation core cache, the serial task queue (`_desktop_turn`), task
  records, and approval/menu routing. Today `_confirm_serial` returns False and
  `_interact` cancels when there is no window.
- The core's working directory is the conversation's project folder, else the
  process cwd (`verna_core.py`, `_execution_context`). When the desktop runs a
  CLI request, the process cwd is the desktop's, so the folder **must** arrive
  through the conversation's project.
- `App/mobile_server.py` already implements the pattern we need (token auth,
  Origin rejection, event log with cursor, approval/menu events, requests that
  run through `_run_desktop_task`). The new host reuses that pattern, not that
  server (the mobile server binds LAN/Tailscale and has a phone-specific API).
- `rich` and `Pygments` are installed in `.venv`; `prompt_toolkit` is not.

## Approaches considered

**A. Whoever holds the model serves everyone else — chosen.** Any Verna
process that owns the engine (desktop, or a CLI when the desktop is closed)
opens a loopback-only local connection; other CLIs attach to it. Each CLI
session is bound to its folder's project; approvals and menus go to the
terminal that asked. Trade-off: opening the desktop while a CLI holds the
model still gives today's GPU-slot error until that CLI exits.

**B. Share only the running llama-server.** The CLI keeps its own engine and
tools but sends inference to the desktop's server. Rejected: the desktop
supervisor unloads, restarts and swaps prompt snapshots without knowing the
CLI exists; a model switch or idle unload would break CLI answers mid-way.

**C. Separate background engine for both.** A headless host owns the model;
desktop and CLI are both clients. Cleanest long-term, but rewires how the
desktop talks to its own engine. Rejected for now as too risky.

Hiro picked A.

## Design

### 1. Engine and host (Python, in-process)

- **Engine.** Extract the window-independent part of the desktop `Api` into an
  engine class (core cache, task queue, `_run_desktop_task`, model operations,
  thinking options, skills, conversations, projects). The desktop `Api`
  becomes engine + window/voice/mobile. The CLI, when it must own the model,
  instantiates the same engine headless. One engine implementation, two
  owners. (Exact split is left to the builder; the desktop's behaviour must
  not change.)
- **Client-routed approvals.** A task can be started *for a host client*.
  For such a task, `confirm` and `interactive_menu` requests are published to
  that client's event stream and answered by that client; they never open a
  desktop dialog. If the client disconnects or does not answer within the
  existing 300 s limit, the request is treated as declined/cancelled (same
  semantics as today's timeout). Desktop-originated tasks are unchanged.
- **Shared queue.** All tasks — desktop, CLI clients — use the existing single
  serial queue, because there is one GPU. A CLI request submitted while
  something else is generating waits; the CLI shows that it is queued.
- **Local host server** (`App/local_host.py`). Loopback HTTP server bound to
  `127.0.0.1` on an ephemeral port, started by whichever process owns the
  engine (the desktop at startup; a CLI when it becomes the owner).
  - Auth: random bearer token per host instance. Rejects any request with an
    `Origin` header and any `Host` header that is not `127.0.0.1:<port>`
    (blocks browser/DNS-rebinding access).
  - Discovery file `<VERNA_DATA_DIR>/cli-host.json`:
    `{pid, port, token, owner: "desktop"|"cli", instance, started}`. The first
    live host keeps the registration; a host that finds a live registration
    from another process does not overwrite it. A host removes its file on
    exit. Clients treat the file as stale if the pid is gone or `/health`
    fails.
  - Events: one held-open streaming response (NDJSON) per client, resumable by
    cursor, carrying text deltas/resets, thinking, tool start/result, context
    usage (ctx used/max, tok/s), task status (queued/running/waiting/finished),
    plan updates, approval and menu requests addressed to that client, and
    model changes. Events are filtered to the client's conversation and its own
    approval/menu requests.
  - Operations (JSON POST/GET): health/state; start or bind a session for a
    folder; send message (text, attachments as local paths, autonomous flag,
    deep-research flag, thinking level, permission level); cancel; answer
    approval; answer menu; list/switch/unload models; thinking options; list
    skills/tools, activate/release skills; list conversations for a project,
    load history, rename, new conversation.
  - Model switch/unload from a CLI is global (one GPU) and **persistent**,
    exactly like switching in desktop Settings: it goes through the existing
    `update_settings`/`select_model` path and becomes the saved default
    (Hiro's decision). It is refused while anything is generating (existing
    rule) and the CLI says when the switch affects the desktop app too.
- **Headless engine scope.** A CLI-owned engine runs chat only: no routine
  scheduler, event triggers, reminders, Discord, voice or mobile server, so
  nothing is scheduled twice if the desktop opens later (routines already
  require the desktop open, per VERNA.md). At startup it does **not** run the
  desktop's `interrupt_stale()`; it only marks tasks it previously owned
  itself (by owner tag) as interrupted. (My call.)
- **GPU hold.** The runtime lock is only taken while a model is loaded, so a
  CLI owner can lose the GPU to a desktop opened before its first message or
  after `/model unload`. To keep anti-goal 1: before loading a model, the
  desktop checks `cli-host.json`; if a live CLI host is registered, it does
  not load and shows a clear notice ("A Verna terminal is using the model;
  close it or use it from there"), instead of the raw GPU-slot error. This is
  the only desktop-visible change. (My call.)
- **Desktop closing.** Unchanged: no new dialog. Attached CLIs see the host
  disappear, report any in-flight answer as interrupted, and fail over. (My
  call.)

### 2. CLI process

- **Startup.** Resolve cwd → read `cli-host.json` → if a live host answers,
  attach. Otherwise become the owner: start the headless engine and local host
  in this process, register, then connect to itself through the same local
  protocol. The UI code therefore has a single code path (always a client).
- **Failover.** If the owner goes away (its CLI exits, desktop closes),
  attached CLIs show a notice and re-run discovery; the first to find nothing
  becomes the new owner. An in-flight answer on the lost host is reported as
  interrupted; the conversation itself is in SQLite and continues.
- **Owner exit.** A CLI that owns the engine and still has attached clients
  warns before exiting ("2 other terminals are using this engine").
- **Folder = session working folder (Hiro's decision: no auto-created
  projects).** The cwd (resolved) is stored with each conversation the CLI
  creates (a conversation→folder record in `workspace.sqlite3`) and sent with
  every task. The engine gives the core a per-task working-folder override:
  the core's `working_directory` becomes project folder if the conversation is
  in a project, else the session folder, else process cwd. This is what makes
  tools run in the right folder when the desktop is the host.
  - If the cwd is inside the folder of an existing Verna project (the most
    specific match, case-insensitive), new CLI conversations are assigned to
    that project, so its instructions and references apply. Otherwise
    conversations stay unassigned; the desktop shows them as ordinary chats.
  - `/resume` and `--continue` list conversations whose stored folder equals
    the cwd (plus, when inside a project, that project's conversations).
  - The "trusted project" permission level treats the session folder as the
    trusted folder when there is no project — except when the session folder
    is a drive root or the user's home folder, where it behaves like "ask".
- **Libraries.** `prompt_toolkit` (new dependency in `requirements.txt`) for
  the input line, multi-line editing, history, completion and key bindings;
  `rich` for Markdown, syntax highlighting, diffs and the status line.

### 3. Command line

```
verna                      interactive session in this folder
verna "fix the tests"      interactive, first message pre-sent
verna -c | --continue      resume the most recent chat for this folder
verna -r | --resume [id]   pick a chat for this folder (or open id)
verna -p "prompt"          print mode: answer to stdout, then exit
   --output-format text|json|stream-json
   stdin is appended to the prompt when piped (cat log | verna -p "explain")
verna --model <name|path>  switch model before starting
verna --effort <level>     thinking level for this session
verna --permission read_only|ask|trusted_project|full_access
verna --auto "task"        run as an autonomous task
verna --install-path       add Verna's bin folder to the user PATH
verna --version / --help
```

Print mode cannot show approvals: calls that need approval are declined unless
the chosen `--permission` level allows them (same as Claude Code `-p`). Exit
code is non-zero when the turn ends incomplete, cancelled or in error.

### 4. Interactive session

- **Layout.** Banner (model, folder, engine owner: "desktop" or "this
  terminal"), conversation scrollback above, input box with a one-line status
  bar below: model · effort · permission level · ctx used/max · tok/s ·
  queue state.
- **Streaming.** Answer text streams live and is rendered as Markdown (code
  blocks highlighted). Thinking streams dimmed and collapses to a one-line
  "thought for 12s" when the answer starts; a key toggles showing full
  thinking.
- **Tool activity.** One line per call: `● file_ops read src/app.py` with a
  spinner, then ✓/✗ and duration; a key expands the last result. `update_plan`
  renders as a checklist. File edits that return diffs show the diff.
- **Approvals.** Inline prompt naming the tool, action and target, with the
  diff/command preview when available: `[y] yes  [a] yes for this chat
  [n] no`. Maps to existing accept / `'conversation'` grant / decline.
- **Menus.** `interactive_menu` renders as an arrow-key list with optional
  free-text answer.
- **Keys.** Enter sends; **Shift+Enter inserts a newline** (Hiro's
  requirement — on Windows the console input records carry the Shift state,
  so the CLI reads it instead of relying on escape sequences; must be verified
  in Windows Terminal, PowerShell console and the VS Code terminal);
  Alt+Enter / Ctrl+J also insert a newline as fallbacks; Esc or Ctrl+C while generating
  interrupts (existing interrupt semantics: partial text kept); Ctrl+C on an
  empty prompt twice exits; Ctrl+D exits; Up/Down history (per folder, stored
  in the data dir); Tab completes commands, skill/tool names and file paths.
- **Mentions.** `@name` selects a tool or activates a skill (existing core
  behaviour, passed through unchanged). `@path` to an existing file (contains
  a `/`, `\` or `.`) attaches it as an attachment instead.
- **Shell escape.** `!command` runs in the folder through the shell, shows the
  output, and offers it as context for the next message. It is a direct user
  action, not a model tool call, so it does not go through approvals.

### 5. Slash commands

| Command | Does |
|---|---|
| `/help` | commands and keys |
| `/model [name]` | list models from the library with the current one marked; switch; `/model unload` |
| `/effort [level]` | show/set thinking level from the model's advertised options |
| `/permissions [level]` | show/set this session's permission level |
| `/skills`, `/skill <name>`, `/skill off [name]` | list/activate/release (existing core commands; CLI adds completion and shows active skills in the status bar) |
| `/tools` | list available tools |
| `/new` (alias `/clear`) | new conversation in this folder |
| `/resume [id]` | picker of this folder's conversations (title, last activity, message count) |
| `/rename <title>` | rename the conversation |
| `/auto <task>` | run as autonomous task with live progress; Esc cancels |
| `/deep` | toggle deep research for the next message |
| `/status` | engine owner, host, model, context, queue, project, permission level |
| `/context` | context usage detail |
| `/history` | reprint the conversation |
| `/exit` (alias `/quit`) | leave |

### 6. Permissions

The CLI session has its own permission level, defaulting to the global level
Hiro set in the desktop app. `--permission` / `/permissions` change it for this
session only; the global setting is not modified. The level is passed per task
(the engine already accepts `permission_level` per task). Verna's own source
still always asks, at every level (existing rule in `tools/permissions.py`).
The status bar always shows the active level.

### 7. PATH install

- `bin\verna.cmd` in the repo: runs `.venv\Scripts\python.exe
  App\verna_cli.py %*` with UTF-8 enabled, preserving the caller's cwd.
- `verna --install-path` (also runnable as
  `.venv\Scripts\python.exe App\verna_cli.py --install-path`) adds `bin` to the
  user PATH in `HKCU\Environment` and broadcasts the environment change. New
  terminals see `verna`. It reports if the folder is already on PATH.

### 8. Language

Everything the CLI itself prints — command names, flags, messages, help text,
labels — is in English (Hiro's decision). Verna's own replies follow whatever
language Hiro writes in, as today.

### 9. Testing

- Host: auth required; Origin and foreign Host rejected; events filtered per
  client; approval/menu for a client task goes only to that client; disconnect
  ⇒ decline; discovery file honoured/stale-detected; second host does not steal
  a live registration.
- Engine extraction: existing desktop tests keep passing unchanged.
- Engine: per-task working folder reaches the core's execution context and
  the permission check; headless engine starts no routines/triggers and does
  not interrupt other processes' tasks; desktop refuses to load while a live
  CLI host is registered.
- CLI: argument parsing, folder handling (stored folder, enclosing project
  match, case, home/drive-root trust exception), print
  mode output formats and exit codes against a fake engine, slash command
  dispatch, `@path` vs `@name` handling, PATH install against a fake registry.
- Real model behaviour and the interactive terminal need a manual run;
  simulated transports do not prove them (VERNA.md rule).
- `VERNA.md` gets a compact CLI entry in the source map and operating notes.

## Known limitation

If a CLI owns the engine and the desktop app is then opened, the desktop
cannot answer until that CLI exits; it shows a notice saying so. Making the
desktop attach to a CLI host is out of scope (it is approach C's rewiring).

## Left to the builder

- The exact engine/`Api` split and module names.
- Event payload shapes and endpoint names.
- Visual details of the banner, status bar, spinners and colours (follow
  DESIGN.md's tone; terminal-appropriate).
- How the CLI renders streaming Markdown (incremental vs. per block).
