# Verna

Verna is a personal AI assistant for Windows that runs entirely on the local PC.
It chats, remembers, and does real work on the computer: files, commands, a
headless browser, other desktop apps, routines and integrations. Approvals,
undo and approval-only learning keep the user in control. There is no cloud
inference account: chat, vision and memory embeddings run on local GGUF
models through **llama.cpp**, or on **Strata** presets.

Verna is built for one person (Hiro) on his own machine. The desktop UI and the
model's replies are in Brazilian Portuguese. The terminal app is in English.

- **Desktop app**: pywebview window (`App/ui/`, HTML/CSS/JS) bridged to Python.
  It runs on Windows (WebView2) and on Linux (GTK + WebKitGTK, see
  [Linux desktop app](#linux-desktop-app)).
- **Terminal app**: `verna`, a full-screen Textual TUI, plus `verna -p` for scripts.
  It also runs on Linux (see [Linux](#linux-terminal-app)).
- **Phone**: *Verna Remote*, an Android app that drives the running PC.
- **Discord**: an optional bot that answers mentions in servers.

## Contents

1. [What Verna does](#what-verna-does)
2. [Install and run](#install-and-run)
   - [Linux (terminal app)](#linux-terminal-app)
   - [Linux desktop app](#linux-desktop-app)
3. [The terminal app (`verna`)](#the-terminal-app-verna)
4. [Inference backends](#inference-backends)
5. [Architecture](#architecture)
6. [Integrations](#integrations)
7. [Development](#development)

---

## What Verna does

| Area | What you get |
|---|---|
| Chat | Streaming answers with visible model thinking, interruption (Interromper / Ctrl+S keeps the partial text), branching, Markdown and math rendering, attachments up to 25 MB per file, screen capture with preview before sending |
| Tools | Files (`file_ops`), commands and code (`run_command`, `execute_code`, `process_session`), tests (`run_tests`), headless Chromium with vision (`browser`), web search and page fetch, downloads, image/video/PDF analysis, desktop control of other Windows apps (`desktop`), clipboard, charts, Spotify, Gmail, MCP servers, and generated tools under `tools/generated/` |
| Memory | Global personal memory (SQLite with local embeddings and a keyword fallback), conversation history search across chats, task checkpoints that survive restarts |
| Projects | A folder, instructions and up to 30 reference files per project. Chats belong to projects and new chats inherit the selected one. Relative paths resolve inside the project folder |
| Tasks | Every desktop message is a task with status, plan, events and real tool calls. Main requests and routines share one serial queue (one GPU). Unfinished tasks are marked interrupted after a restart and can be resumed without replaying actions |
| Autonomous mode | Auto keeps the selected permission level and groups outstanding approvals. Long tasks finish through `concluir_tarefa_autonoma` with verified deliverables (current-source test receipts, `verify_artifact` hashes), or report `incomplete` honestly |
| Approvals | Four permission levels (read-only, ask, trusted project, yolo), per-conversation "allow" grants, and approvals routed to the window or terminal that started the task |
| Undo | The desktop **Changes** panel and the terminal `/undo` restore files Verna wrote or deleted, per task and per file, keeping conflicts with later edits |
| Learning | Lessons suggested after corrections and in periodic reviews (facts, preferences or new skills). Nothing applies until approved in the **Aprendizado** panel |
| Skills | Markdown procedures in `skills/`, activated with `@name`, `/skill name`, by suggestion, or by the model |
| Scheduling | Reminders (Windows or Linux desktop notifications), routines (once / interval / weekly) and event routines (folder, Gmail, local webhook, system events). These run while the app is open or minimized |
| Voice | Dictation with local faster-whisper. Opt-in hands-free mode ("Verna" wake word or Ctrl+Alt+V) with Piper neural speech |
| Remote | Verna Remote on Android, and the Discord bot |

Verna's personality (sarcastic, playful, efficient) lives in `PERSONALIDADE` in
`App/verna_core.py`. Its working rules live in [VERNA.md](VERNA.md). The model
reads that guide on every turn (see [Documentation map](#documentation-map)).

---

## Install and run

### Requirements

- Windows 10/11 for everything. On Linux, the harness, the terminal app and
  the desktop window run too (see [Linux](#linux-terminal-app) and
  [Linux desktop app](#linux-desktop-app)); desktop control of other apps and
  the command sandbox stay Windows-only.
- Python 3.14, the tested version on Windows (3.13 was tested on Linux).
- A llama.cpp build with `llama-server.exe` and a GPU backend DLL, or an
  installed Strata. Verna can download and update official llama.cpp ROCm
  builds itself once one is configured (see [Updates](#updates)).
- GGUF model files. Vision needs a matching projector (`mmproj`). Memory uses a
  separate embeddings GGUF.

### Install

From the repository folder in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
```

Optional extras:

| File | Adds |
|---|---|
| `requirements-dev.txt` | pyright, for development and as the post-edit fallback when Ruff is missing |
| `requirements-mcp.txt` | the MCP client SDK |
| `requirements-discord.txt` | discord.py for the Discord bot |

### Linux (terminal app)

On Linux, Verna is the `verna` terminal app and `verna -p`, plus the desktop
window (see [Linux desktop app](#linux-desktop-app)): the same harness, tools,
memory, approvals and undo, with commands in bash. Desktop control of other
apps (`desktop`) and the command sandbox are Windows-only.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt   # Windows-only packages are skipped
.venv/bin/python -m playwright install chromium       # optional: the browser tool
bin/verna --install-path                               # links ~/.local/bin/verna
```

There is no settings window, so choose the llama.cpp server and models with
`verna --setup`:

```bash
verna --setup --server ~/llama.cpp/build/bin/llama-server --model ~/models/qwen3-8b-q4_k_m.gguf
verna --setup --embedding ~/models/nomic-embed-text-v1.5.Q8_0.gguf   # optional: semantic memory
verna --setup                                                        # show the current setup
```

`--server` is any Linux `llama-server` (your own build or an official release).
A GPU backend library is usually built in, so `--backend` is only needed for a
build that loads it from a separate `libggml-*.so`. `--context` and `--port`
set the context window and port. Everything is checked and saved together in
`config/llamacpp.json`; the server starts with the next message.

To run on a [Strata](#strata) preset instead (Strata for Linux, with `strata` on
`PATH`):

```bash
verna --setup --use strata --strata-preset Office    # lists the saved presets; an unknown name is refused
verna --setup --strata-cli ~/strata/bin/strata       # only when strata is not on PATH
verna --setup --strata-url http://127.0.0.1:8080 --strata-key - < key.txt   # a server you started yourself
verna --setup --use llamacpp                         # back to llama.cpp; the preset is kept for next time
```

`--strata-preset ""` uses whichever instance is running. `--strata-key` reads
the key from standard input so it stays out of shell history, and the status
only says whether one is set. The status shows the saved presets (the chosen
one marked `*`), what Strata is running and whether the next message will
work. Switching is refused while another Verna is running (it would keep its
model loaded): use `/backend` or `/model` there. The llama.cpp embeddings model
still serves memory search with Strata.

What differs from Windows:

| | Windows | Linux |
|---|---|---|
| Shell for `run_command` | Windows PowerShell 5.1 (Git Bash on request) | bash (`sh` if bash is missing) |
| `tty=true` commands | ConPTY | a pseudo-terminal |
| Owned processes | job objects | process groups; a runner left by a crashed Verna is stopped the next time one starts |
| GPU slot lock | `msvcrt` lock | `flock` |
| Runtime libraries | `PATH` | `LD_LIBRARY_PATH` |
| Night shift schedule | `schtasks` | a `crontab` line (`verna --replay --help`) |
| Strata CLI | `strata.cmd` in `%LOCALAPPDATA%\Programs\Strata`, then `PATH` | `strata` on `PATH` (or `--strata-cli`); a stuck command is killed with everything it started |

In the prompt, Ctrl+J or Alt+Enter inserts a newline; Shift+Enter does too in
terminals that report it (most Linux terminals send it as a plain Enter).

### Linux desktop app

The same window as on Windows, drawn by WebKitGTK through pywebview's GTK
backend. PyGObject builds against the system's GObject introspection and
cairo, so install those and WebKitGTK first, then the requirements:

```bash
sudo pacman -S webkit2gtk-4.1 gobject-introspection cairo pkgconf   # Arch
sudo apt install gir1.2-webkit2-4.1 libgirepository-2.0-dev libcairo2-dev pkg-config python3-dev   # Debian/Ubuntu
.venv/bin/python -m pip install -r requirements-linux-desktop.txt
bin/verna --install-desktop        # application-menu entry (verna.desktop) and ~/.local/bin/verna-desktop
verna-desktop                      # or bin/verna-desktop
```

`--install-desktop` writes `~/.local/share/applications/verna.desktop`. It
never replaces a `verna.desktop` it did not write. The window's app id is
`verna`, which matches that entry (icon and taskbar grouping) and names the
global shortcut.

Choose the llama.cpp server and models in **Configurações** as on Windows
(`verna --setup` still works). The file pickers show every file for
`llama-server` (Linux builds have no extension) and `*.so` for the backend,
which is optional on Linux.

What the window uses on Linux:

| | Windows | Linux |
|---|---|---|
| Web engine | WebView2 | WebKitGTK 4.1 (GTK 3) |
| Reminder and routine notifications | toast (PowerShell) | `org.freedesktop.Notifications` on D-Bus (any notification daemon), else `notify-send` |
| Open a result / show in folder | `os.startfile` / Explorer | `xdg-open` / `org.freedesktop.FileManager1` (selects the file), else the folder |
| Screen capture (composer button, `take_screenshot`) | Pillow | Pillow on X11; under Wayland `grim` (Hyprland, Sway), `spectacle` (KDE) or `gnome-screenshot` |
| Ctrl+Alt+V (hands-free) | `RegisterHotKey` | the XDG GlobalShortcuts portal (see below) |
| Read-aloud voices (**Voz** panel) | installed Windows voices | the Piper voices, downloaded on first use |
| VRAM in **Inferência** | GPU performance counters | amdgpu sysfs counters, else `nvidia-smi` |
| `volume_control` / `open_app` | Core Audio (pycaw) / `os.startfile` | `wpctl` (PipeWire), else `pactl` / a path, a command on `PATH` or an installed `.desktop` app |
| llama.cpp updates | `win-rocm` zip | `ubuntu-rocm` tar.gz (needs ROCm installed), in `~/.local/share/verna/runtime` |
| Removable-drive and screen-lock routines | drive flags / `LogonUI.exe` | udisks mounts (`/run/media`) and sysfs `removable` / a locker process (`hyprlock`, `swaylock`...) or logind's `LockedHint` |

**Ctrl+Alt+V under Wayland.** Wayland does not let an app grab keys, so Verna
asks the desktop through the GlobalShortcuts portal when the shortcut is turned
on in **Voz**. KDE and GNOME 48+ show a dialog to accept the keys. Hyprland
lists the shortcut (`hyprctl globalshortcuts`) and you bind it yourself:
`bind = CTRL ALT, V, global, verna:voice` in `hyprland.conf`, or
`hl.dsp.global("verna:voice")` in a Lua config. Without `verna.desktop` the
portal picks another app name (the one shown by `hyprctl globalshortcuts`).
The **Voz** panel shows what is still missing.

`verna -p` appends piped stdin to the prompt. Where stdin is a pipe that never
closes (some job runners), run it with `< /dev/null`.

### Start the desktop app

```powershell
.\.venv\Scripts\python.exe App\verna_ui_bridge.py
```

Built-in tool schemas are cached in `tools/__pycache__/verna-tool-schemas.json`,
keyed by the hash of every `tools/*.py` (generated tools by their own digest), so
starting the engine imports a tool's module only on its first call (~0.5 s instead
of ~3.6 s). Any tool edit rebuilds the cache on the next start.

Restart the app after changing native code, tool schemas or the UI. Edits to
`VERNA.md` and skills are picked up on the next turn.

### First run: choose a model

Open **Configurações → Modelo e inferência**.

1. Under **Backend de inferência**, keep **llama.cpp** or choose **Strata** (see
   [Inference backends](#inference-backends)).
2. For llama.cpp, use **Escolher pasta** to point at your GGUF folder (subfolders
   are searched), then pick a model. Picking loads nothing. It previews layers,
   context limit, MTP and projector, plus the exact `llama-server` command.
3. In **Arquivos e servidor**, choose `llama-server.exe`, the GPU backend DLL and
   the embeddings model.
4. Click **Carregar modelo**. Verna loads the model with these settings and saves
   the selection only after the load succeeds. **Salvar sem carregar** saves for
   the next message. A failed load keeps the previous selection.

### Where data lives

Personal data defaults to `%USERPROFILE%\.verna`. Set `VERNA_DATA_DIR` to use
another folder. Databases, caches, local configs and secrets are git-ignored.
Never commit them.

| Location | Contents |
|---|---|
| `DATA_DIR\workspace.sqlite3` | Projects, chat links, tasks, summaries, routines, artifacts, settings (permission level, timeouts, learning), CLI session folders, undo originals. The first migration of an old store leaves a `.pre-v1.bak` copy |
| `DATA_DIR\memory.sqlite3` | Personal memory |
| `DATA_DIR\actions.sqlite3` | Action log: every real tool call with arguments, result, duration, origin. Credential-like fields are masked |
| `DATA_DIR\inference-requests.sqlite3` | Request metadata only, last 5000 calls (migrated once from the old `ollama-requests.sqlite3` name) |
| `DATA_DIR\attachments\`, `screenshots\`, `browser\`, `piper-voices\` | Imported files, screen captures, browser captures, downloaded Piper voices |
| `DATA_DIR\cli-host.json`, `cli-logs\`, `cli-tui.json` | Local host registration, logs of terminal-owned engines, TUI settings (theme) |
| `DATA_DIR\spotify_pkce_token.json` | Spotify token |
| `DATA_DIR\conversations.db`, `reminders.db` | Conversations, messages (FTS index), branches, task checkpoints; reminders. Copied once from the old `tools\` location on first run (the old file stays as a backup) |
| `DATA_DIR\mobile.json` | Verna Remote pairing secret (moved once from `.runtime\`) |
| `DATA_DIR\prompt-snapshots\`, `file-digests.json`, `strata-runtime.json` | llama.cpp KV snapshots per conversation and agent; remembered SHA-256 of large model/runtime files (re-hashed when size or time changes); the last Strata preset's context and thinking options |
| `%USERPROFILE%\.verna\credentials.json`, `gmail_token.json` | Gmail OAuth client and token. This is a fixed path that ignores `VERNA_DATA_DIR` (a fallback client name is `gmail_credentials.json`) |
| `tools\page_cache.db`, `verna_notes.db` | Fetched page cache, legacy notes |
| `.runtime\` | Discord history, runtime scratch |
| `config\llamacpp.json`, `config\inference.json`, `config\mcp.json` | llama.cpp settings, backend choice, MCP servers (all git-ignored) |
| `%LOCALAPPDATA%\Verna\runtime`, `models` | Usual home of llama.cpp builds and models |

### Environment variables

All are optional. Each is read when the process starts unless noted.

| Variable | Purpose |
|---|---|
| `VERNA_DATA_DIR` | Data folder (default `%USERPROFILE%\.verna`) |
| `VERNA_LLAMACPP_CONFIG` / `VERNA_INFERENCE_CONFIG` | Other paths for `config/llamacpp.json` / `config/inference.json` |
| `VERNA_MODEL`, `VERNA_VISION_MODEL`, `VERNA_EMBED_MODEL` | Override the internal aliases `local-chat` / `local-embeddings`. You do not need to match these to GGUF file names |
| `VERNA_TASK_TIMEOUT` (3600), `VERNA_CHAT_TIMEOUT` (3600), `VERNA_AUTONOMOUS_TIMEOUT` (12000), `VERNA_TOOL_CREATION_TIMEOUT` (1800) | Deadlines in seconds. The task limit caps the others. An environment value wins over **Configurações → Prazos** and locks that field. Read on every use |
| `VERNA_TIMEZONE` | Time zone for reminders and routines (the default is in `tools/reminders.py`) |
| `VERNA_WEBHOOK_PORT` | Port of the local webhook trigger server (default 8766) |
| `VERNA_INFERENCE_CONCURRENCY` (1) | Concurrent inference requests admitted by Verna. The backend must also support concurrent generation |
| `VERNA_FFMPEG`, `VERNA_BROWSER_EXE` | FFmpeg executable for video analysis. Edge/Chrome for `desktop_open` |
| `VERNA_PYTHON` | Python used by `bin\verna.cmd` instead of `.venv` |
| `VERNA_DISCORD_ENABLED`, `DISCORD_BOT_TOKEN`, `DISCORD_ALLOWED_TOOLS` | Discord bot (see [Discord](#discord)) |
| `SPOTIPY_CLIENT_ID`, `SPOTIPY_REDIRECT_URI` | Spotify PKCE (see [Spotify](#spotify)) |
| `VERNA_HOOKS_CONFIG` | Another path for `config/hooks.json` (see [Hooks](#hooks)). Read on every use |
| `VERNA_COMMAND_SANDBOX` (`1`/`0`) | Forces the [command sandbox](#command-sandbox-windows) on or off, over its saved setting |

---

## The terminal app (`verna`)

### Put it on PATH

```powershell
.\.venv\Scripts\python.exe App\verna_cli.py --install-path
```

This adds `bin\` to the user PATH (`HKCU\Environment`). Open a new terminal
afterwards. On Linux, `bin/verna --install-path` links `~/.local/bin/verna` to
the `bin/verna` launcher instead (and says so if `~/.local/bin` is not on PATH). `bin\verna.cmd` runs `.venv\Scripts\python.exe App\verna_cli.py`
(or `%VERNA_PYTHON%`) with UTF-8 enabled and keeps the caller's folder as the
working folder. In any folder, `verna` opens a session there.

### Command line

| Usage | Does |
|---|---|
| `verna` / `verna "prompt"` | Full-screen app, optionally sending a first message |
| `verna -c` / `--continue` | Continue the latest conversation for this folder |
| `verna -r [ID]` / `--resume [ID]` | Pick one of this folder's conversations, or open `ID`. A word after `-r` is read as the id, so put the prompt first |
| `verna -p "prompt"` / `--print` | Print mode: one turn, answer to stdout, exit |
| `--output-format text\|json\|stream-json` | Print-mode output format |
| `--model NAME` | Switch model before starting (a GGUF, or a Strata preset when Strata is the backend) |
| `--effort LEVEL` | Thinking level for this session |
| `--permission read_only\|ask\|trusted_project\|yolo` | Permission level for this session only |
| `--auto` | Run the prompt as an autonomous task |
| `--setup [--use llamacpp\|strata] [--server PATH] [--model PATH] [--strata-preset NAME] ...` | Show or choose the chat backend: llama.cpp server and models, or a Strata preset (see [Linux](#linux-terminal-app)) |
| `--install-path`, `--version`, `--help` | Setup and info |

Interactive mode is the full-screen app only. Without the `textual` package
installed, `verna` exits with an error that tells you to install the
requirements. `verna -p` still works without it.

### Print mode

- Piped stdin is appended to the prompt: `Get-Content log.txt | verna -p "explain"`.
- No approvals can be shown, so calls that need approval are declined unless
  `--permission` allows them.
- `text` prints the answer. `json` prints `{result, status, conversation_id}`.
  `stream-json` prints every engine event as one JSON line, then that object.
- In print mode, `--resume` needs an explicit id.

| Exit code | Meaning |
|---|---|
| 0 | completed |
| 1 | error, or host lost |
| 2 | usage error (missing prompt, bad `--model` / `--effort` / id) |
| 3 | incomplete or interrupted |
| 130 | cancelled |

### How the terminal finds the engine

Only one process may own the model and the GPU. llama.cpp enforces this with a
`runtime-owner.lock` file.

- The owner (the desktop app, or the first terminal when the desktop is closed)
  runs a **local host** (`App/local_host.py`). It listens on 127.0.0.1 only, on
  an ephemeral port, with a per-instance bearer token. It rejects any request
  with an `Origin` header and any foreign `Host` header. Discovery goes through
  `DATA_DIR\cli-host.json`.
- `verna` attaches to a live host. If none answers, it starts a **headless
  engine** in its own process, registers as the host, and connects to itself.
  The UI code always runs as a client.
- Each client gets its own NDJSON event stream filtered to its conversation.
  Approvals and menus for a terminal's task go only to that terminal. An
  approval left unanswered for 300 s, or a terminal that disconnects, counts as
  declined.
- **Failover**: when the owner goes away, attached terminals report any
  in-flight answer as interrupted. They then run discovery again, and the first
  to find no host becomes the new owner. Conversations live in SQLite and
  continue.
- **Headless engines run chat only**: no routines, triggers, reminders, Discord,
  voice or mobile server. A terminal owner logs engine output to
  `DATA_DIR\cli-logs`.
- **The desktop yields** while a terminal owns the model. It shows a notice,
  loads no model and runs no turns. It refuses task resumes, marks routines as
  missed, and refuses backend switches and Strata updates.
- Switching the model from a terminal is global and saved, like doing it in
  Settings. Switching is refused while anything is generating.

**Known limitation:** cancellation works per conversation in the engine. One
terminal that disconnects or cancels can also cancel another client's queued
turn in the same conversation.

### Session folder rule

- The terminal's working folder is the session folder. It is stored with each
  conversation the terminal creates, and tools run there.
- If the folder is inside an existing Verna project (the most specific match,
  case-insensitive), new conversations join that project. They get its
  instructions and references, and tools use the project folder.
- `--continue`, `--resume` and `/resume` list conversations stored for this
  folder, plus the enclosing project's conversations.
- Resuming never rebinds. A chat bound to another folder keeps running in that
  folder (the CLI says so). A desktop chat stays unbound.
- At the **trusted project** level, the session folder counts as trusted,
  except a drive root, the home folder or its ancestors, and Windows system
  folders. Those behave like **ask**.
- The permission level is per session (`--permission`, `/permissions`). The
  global desktop setting is never changed.

### Full-screen app

One full-width column in the desktop app's Grafite (dark) / Papel (light) colours. Design:
`docs/superpowers/specs/2026-12-01-tui-redesign-design.md`.

- **Home screen**: `◆ verna` with the model and backend, a greeting in Verna's voice, the
  prompt, and this folder's three most recent conversations (`1`–`3` on an empty prompt
  resumes one). The footer shows the folder, the branch (`✓` when clean) and the keys.
- **Chat screen**: a top line with the conversation title, model · backend, a context meter
  and the last round's cached share (the live tok/s while tokens stream). A narrow gutter says
  who is speaking (`you` / `verna`; `›` / `◆` below 100 columns).
  - Thinking is one dim line (`∴ thought for 6s`, Ctrl+T reads it).
  - Tool steps form a tree under the answer (verb, target, time); edits show `+N −M` and a
    3-line diff, failures their error line. When the turn ends the tree folds to one line
    (`▸ 7 steps · read 3 · edited 2 · ran 2`); click it or press Ctrl+O to open it.
  - A receipt line closes each turn: time, model rounds, tokens, cached share.
  - While a plan runs, a one-line plan strip sits above the prompt.
  - The bottom line shows the mode and only the keys that work right now.
- **Glance** (Ctrl+G, or Ctrl+B / `/glance` / `/side`): a sheet above the prompt with
  CONTEXT (meter, use, cache, why the prompt was re-read), CHANGES (files with `+/−`; `d` diff,
  `u` undo), RUNNING (background commands) and SESSION (model, effort, permission, mode,
  skills, engine, folder, version). Esc closes it.
- **Cost cockpit** (`App/cache_ledger.py`): after every model round the core
  reports prompt, cached and generated tokens, prefill/decode time, and why
  the prompt prefix was re-read if it was ("system prompt changed", "tool list
  changed", "thinking setting changed", "history trimmed", "earlier message
  rewritten", "server dropped its cache"). `/cost` prints the round table.
- **Home screen**: also shows the latest night-shift report once (see
  [Night shift](#night-shift)).
- **Modes** (Tab cycles them):
  - **Chat**: a normal turn.
  - **Auto**: an autonomous task.
  - **Plan**: that turn alone runs `read_only`. The session's own permission
    does not change.
- **Finder**: one search above the prompt. `/` searches commands (with their current
  value and key), then files and conversations; `@word` searches the folder's files; `#`
  searches this folder's conversations. Ctrl+P types `/`, Ctrl+L types `#`. ↑↓ choose, Tab
  completes, Enter runs / attaches / opens, Esc closes and keeps the text. Pickers and
  dialogs (model, theme, changes, undo, keys) slide up from the bottom as sheets.
- **Input**:
  - `@path` attaches an existing file. `@name` selects a tool or activates a
    skill.
  - `!command` runs in the folder and sends its output with the next message.
- Approvals, Verna's menu questions and the end of a plan-mode turn are cards in the
  conversation. An approval shows the tool, action, target and preview: `y` once, `a` to always
  allow exactly what the hint names (for example ``python -m pytest`` in that folder), `n` / Esc
  for no (then you may say why in the prompt). Menus take `1`–`9` or ↑↓ Enter. A plan card takes
  `y` (switch to Auto and go) or `n` (keep planning). If you are typing when a card arrives, press
  Tab first. Commands typed while a turn runs wait in a queue (read-only ones run at once).
- After a turn that changed files or ran checks, a dim line states the facts:
  files changed, tests passed or failed (and whether on the current files),
  failed commands or changes.
- Themes: `verna-dark` (default, Grafite), `verna-light` (Papel), `verna-contrast`. The
  choice is saved in `cli-tui.json`. `verna --ascii` (or `VERNA_ASCII=1`) draws with ASCII
  only; a plain Windows console gets it automatically.

### Slash commands

| Command | Does |
|---|---|
| `/help` | Commands and keys |
| `/model [name]`, `/model unload` | List, switch or unload models (GGUFs, or Strata presets when Strata is active). The change is global and saved |
| `/effort [level]` | Thinking level from the model's advertised options |
| `/permissions [level]` | This session's permission level |
| `/skills`, `/skill <name> [task]`, `/skill off [name]` | List, activate or release skills (handled by the core) |
| `/tools` | Available tools |
| `/new` (`/clear`), `/resume [id]`, `/rename <title>`, `/sessions` | Conversations in this folder |
| `/auto <task>` | Autonomous task with live progress |
| `/deep` | Deep research for the next message |
| `/status`, `/context`, `/history` | Engine/host/backend/model/queue/folder/project; context usage; reprint the conversation |
| `/cost` | Per-round tokens, cache reuse, prefill/decode time and cache-miss reasons for this conversation |
| `/keep [note]` | Save the last finished task as a night-shift replay case (git repo with a test command) |
| `/backend [llamacpp\|strata]` | Switch the inference backend (picks a Strata preset) |
| `/changes`, `/undo` | Files changed in this conversation with diffs; restore them |
| `/theme [dark\|light\|contrast]`, `/copy`, `/export`, `/files`, `/glance` (`/side`), `/keys`, `/restart` | TUI helpers; `/restart` relaunches Verna so its own code changes take effect |
| `/exit` (`/quit`) | Leave |

### Keys

| Key | Does |
|---|---|
| Enter | Send |
| Shift+Enter / Ctrl+J / Alt+Enter | New line. `App/tui/keys.py` patches Textual's Windows input so Shift+Enter works |
| Esc | Close Glance, answer a waiting card with its default, else interrupt the turn (press twice to stop waiting) |
| Ctrl+C | Interrupt while busy, clear the box, or quit when pressed twice on an empty box |
| Ctrl+D (Ctrl+Q) | Quit. A pending approval is answered no and a running turn is cancelled |
| Tab | Complete the highlighted slash command while typing; on an empty box, cycle mode Chat / Auto / Plan |
| Ctrl+P / Ctrl+L | Finder on commands (`/`) / on conversations (`#`) |
| Ctrl+G (Ctrl+B) | Glance |
| y / a / n, 1–9 | Answer the card waiting on you (Tab first while typing) |
| 1–3 | Home: resume a recent conversation |
| Ctrl+T | Show / hide thinking |
| Ctrl+O | Expand the running step's output, or open / fold the newest tool tree |
| Ctrl+K | Model |
| PageUp / PageDown, Ctrl+Home / Ctrl+End | Scroll the conversation |
| F1 | Key list |

---

## Inference backends

`tools/inference_backend.py` is the one dispatcher for chat. It reads
`config/inference.json`. A missing file means llama.cpp:

```json
{"backend": "llamacpp", "strata": {"preset": null, "cli": null, "url": null, "api_key": null}}
```

**Embeddings always use the llama.cpp embedding runtime.** Keep llama.cpp
configured even when Strata is the chat backend.

### llama.cpp

- Verna launches and supervises `llama-server` itself
  (`tools/llamacpp_backend/`). It loads on demand and stops when the app exits.
- Settings are stored in `config/llamacpp.json`, migrated from the old
  `.runtime/llamacpp.json`. They include the executable, GPU backend DLL,
  models folder, context, GPU offload, threads, batch, Flash Attention, KV cache
  types, generation and sampling, thinking budget, draft/MTP, projector and
  embeddings. Settings are remembered per model.
- New models start with up to 32768 context and no draft. Draft tokens = 0
  disables speculation. Main-GGUF MTP and a separate draft model are different
  modes.
- Thinking follows the model's chat template, and its stream is shown
  separately. Template fixes live in `chat_templates.py`. Prompt caching
  (`cache_prompt`, slot snapshots) cuts reprocessing.
- Vision needs a projector. `<model>-mmproj.gguf`, or the only projector in the
  folder, is detected automatically, and you can override it in the UI.
- Switching models is blocked during generation.

### Strata

- Verna uses a **saved Strata preset**, which keeps Strata's own tuning and
  drafters. It does not edit presets. Setup, downloads and tuning stay in the
  Strata app.
- Connection order:
  1. A manual `url` / `api_key` in `config/inference.json` (loopback only).
  2. A running `strata launch` instance (the chosen preset, or any ready one if
     no preset is set).
  3. Otherwise Verna starts the preset in the background on first need.
- Verna stops only an instance **it** started (on exit or when switching away).
- The CLI is found at `%LOCALAPPDATA%\Programs\Strata\control\bin\strata.cmd`
  (Windows), then on PATH (`strata.cli` overrides). A key read from the CLI
  stays in memory; a manual `api_key` is saved in `config/inference.json`
  (mode 600 on Linux).
- On Linux, choose all of this with `verna --setup --use strata ...` (see
  [Linux](#linux-terminal-app)).
- If Strata is selected but unavailable, Verna shows an error. It never
  silently falls back to a different model.
- With Strata active, `/model` and `--model` list and pick presets. They never
  load a GGUF.

### Switching

Use **Backend de inferência** in Settings, `/backend` in the TUI, the palette, or
`verna --setup --use` when no Verna is running.
Switching is refused while a generation runs. It **releases the other backend
first** (only one model on the GPU): moving to Strata unloads the llama.cpp chat
runtime, and moving away from Strata stops a Verna-started instance.

### Updates

**Configurações → Atualizações** has one card per backend. Updates are disabled
while generating, and only one runs at a time (`tools/backend_updates.py`):

- **llama.cpp**:
  - Verna checks official `ggml-org/llama.cpp` `b<N>` releases for the Windows
    ROCm zip (the Ubuntu ROCm tar.gz on Linux, which needs ROCm installed).
  - The update downloads into a new `llamacpp-rocm-b<N>` folder beside the
    current build and test-starts it. Only after that test does Verna switch
    `config/llamacpp.json`.
  - Old folders stay on disk, so **Voltar para** rolls back.
- **Strata**: runs Strata's own signed `strata update` for the engine and
  control. The Strata desktop app updates itself.

---

## Architecture

### Layers

```
 Desktop window (App/ui, pywebview)     Terminal (App/tui → App/cli Session/HostClient)
            │                                         │  HTTP + NDJSON, loopback, token
            ▼                                         ▼
 Api (App/verna_ui_bridge.py) ──extends──▶ VernaEngine (App/engine.py) ◀── LocalHost (App/local_host.py)
   + window, voice, mobile, reminders,       conversation cores, serial task queue,
     Discord, routines/triggers              models, skills, approvals routing
                                                      │
                                                      ▼
                                      VernaCore (App/verna_core.py) + harness
                                                      │
                          tools/registry.py ─ permissions ─ action log ─ verification
                                                      │
                                   tools/inference_backend.py → llama.cpp | Strata
```

A terminal that owns the engine runs `VernaEngine(headless=True)` plus a
`LocalHost`. It never runs a second copy of the agent loop.

### Source map

| Concern | Owning source |
|---|---|
| Personality, agent loop, project injection | `App/verna_core.py` (+ `core_context_budget.py`, `core_delivery.py`, `core_task_state.py`, `core_response_parsing.py`) |
| Prompt assembly, `VERNA.md` loading, turn lifecycle, streaming | `App/harness.py`, `App/runtime_harness.py` |
| Context, compaction, checkpoints | `App/prompt_context.py`, `App/context_compaction.py`, `App/task_checkpoint.py`, `tools/task_checkpoint.py` |
| Engine and desktop bridge | `App/engine.py`, `App/verna_ui_bridge.py`, `App/ui_session.py`, `App/runtime_services.py`, `App/ui/` |
| Projects, tasks, queue, routines, artifacts, learning hooks | `App/workspace_features.py`, `tools/workspace_store.py` |
| Terminal | `App/verna_cli.py`, `App/cli/` (args, bootstrap, client, session, commands, print mode, install, reconnect), `App/tui/`, `App/local_host.py`, `App/cli_sessions.py`, `bin/verna.cmd` |
| Tool discovery, protocol, results | `tools/registry.py`, `tool_catalog.py`, `tool_protocol.py`, `tool_result.py` |
| Permissions, audit, verification, cancellation | `tools/permissions.py`, `action_log.py`, `action_history.py`, `verification.py`, `verify_artifact.py`, `execution_control.py`, `operation_guard.py` |
| Command sandbox, hooks | `tools/write_sandbox.py`; `App/hooks.py`, `App/core_hooks.py` |
| Files and commands | `tools/file_ops.py`, `file_editing.py`, `text_reader.py`, `repository_search.py`, `run_command.py`, `process_session.py`, `terminal_process.py`, `owned_process.py`, `post_edit_check.py`, `repo_map.py` |
| Explore subagent | `App/explore_agent.py`, `tools/explore.py` |
| Undo | `App/file_undo.py` |
| Inference | `tools/inference_backend.py`, `tools/llamacpp_backend/`, `tools/strata_backend/`, `model_config.py`, `inference_queue.py`, `inference_telemetry.py`, `inference_metrics.py`, `backend_updates.py` |
| Browser and vision | `tools/browser*.py`, `vision_support.py`, `analyze_image.py`, `analyze_video.py` |
| Memory and history | `tools/memory.py`, `conversation_store.py`, `conversation_history.py` |
| Skills and generated tools | `tools/skills.py`, `skills/`, `tools/generated_tool_support.py`, `tools/generated/` |
| Learning | `App/learning.py` |
| Scheduling | `tools/reminders.py`, `App/reminder_service.py`, `tools/routines.py`, `App/event_triggers.py` |
| MCP | `tools/mcp_client.py`, `tools/mcp_tools.py` |
| Voice | `App/voice_service.py`, `voice_conversation.py`, `voice_tts.py` |
| Discord / Android | `App/discord_service.py`; `App/mobile_server.py`, `mobile_features.py`, `tailscale_connection.py`, `App/ui/mobile.js`, `android/` |
| Contextual panel | `App/contextual_activity.py`, `App/activity_inbox.py`, `App/ui/context-activity.js` |
| Tests and evaluations | `tests/`, `experiments/` (git-ignored reports go to `output/`) |

### How a turn flows

1. **Entry.** The desktop, a terminal, a routine, the phone or Discord submits
   a message. The engine creates a task and puts it on the serial queue.
2. **Prompt.**
   - `App/harness.py` builds one system message from the personality,
     `VERNA.md` (loaded from the app folder, UTF-8, at most 40000 characters,
     kept under 4000 by a test because guide length measurably costs speed;
     a missing or oversized guide fails the turn explicitly), explicit project
     instructions and approved preferences.
   - The project's own instruction files (`App/project_rules.py`): from the
     repository root down to the session folder, each folder's `VERNA.md`
     (lessons written by `session-closure`) and its `AGENTS.md`, or `CLAUDE.md`
     where there is no AGENTS.md. One user-role block at a fixed place, at most
     12000 characters, unchanged until a file changes.
   - Project references, memories, retrieved chats, checkpoints and summaries
     go in as user-role **data**, never as instructions.
   - The history is kept stable before the variable data so llama.cpp can reuse
     its prompt cache.
3. **Context budget.** The window is the configured context capped by the
   model's limit, minus room for output, tool schemas and template overhead.
   Older turns are compacted into factual handoffs (`context_compaction.py`).
   Tool call/result groups stay together.
4. **Inference.**
   - `RuntimeHarness` streams through a bounded queue. It checks
     cancellation and deadlines even when no tokens arrive.
   - Native tool calls are parsed strictly. Malformed calls get a bounded
     retry using a JSON envelope.
5. **Tools.**
   - The model starts with `load_tools`, `execute_code`, `file_ops` and
     `skills`, plus `run_command`, `run_tests` and `update_plan` while a project
     or terminal folder is active (loading a schema mid-conversation changes the
     tool header, which makes llama.cpp re-read the prompt). It loads other
     schemas as needed; a known tool called directly still runs and its schema
     stays loaded.
   - `tools/tool_input_repair.py` fixes calls whose intent is unambiguous
     (tool names from other harnesses such as `bash`/`Read`/`Edit`, `filePath`
     style argument names, `"20"` for an integer, a bare string for a string
     array, a missing `execute_code` language inferred from the code) before
     permissions and validation, and tells the model the right form. The full
     schema is validated before dispatch.
   - Edits that need no old text (`tools/symbol_edit.py`): `symbol="Class.method"`
     replaces a Python definition (decorators included, re-indented to fit) with
     the full new one; `lines=[a, b]` replaces lines from a `numbered: true` read
     and requires that read's `expected_revision` (a stale one answers with the
     current numbered lines and a fresh revision). Batches apply bottom-up, all or
     nothing. On a ~20 tok/s local model this skips decoding the `find` half.
   - `file_ops` find/replacement edits try the exact text first. If it is absent,
     `tools/edit_matching.py` accepts a unique near-copy (typographic quotes,
     trailing whitespace, a constant indentation shift, pasted line numbers),
     re-indenting the replacement to fit. A miss reports an already-applied
     edit, or the closest numbered lines and the first line that differs.
     Reads show LF; on CRLF or mixed files each edited line keeps its own
     ending. Reads page 16000 characters by default (40000 max) and return the
     text, where to continue and a short revision, nothing else. A write may
     replace a file read earlier in the conversation if it is unchanged since;
     a file changed outside since that read is a conflict (reread it).
   - When the model releases a finished skill, its text stays in the sent
     history (no re-read) and is the first thing dropped when history is trimmed.
   - The third identical consecutive call in a turn is not run again (polling
     and screen observation excepted). A failed command may run again after a
     successful file change (fix and re-test); blind replays stay blocked.
   - Every model round makes the model think again, so reads batch:
     `file_ops` read with `paths=[...]` (globs allowed) returns up to 20 files
     under one shared budget, each with its own revision for later edits. After
     two one-file read rounds in a row, the result suggests this once per turn.
   - Up to four independent reads run in parallel. Mutations, browser calls and
     generated tools run in order.
   - Commands run in owned process trees (a kill-on-close Job Object). Shell
     text runs in Windows PowerShell 5.1; text PowerShell cannot parse (nothing
     ran, usually bash syntax) is re-run in Git Bash and the result says so. A
     command still running after 2 minutes moves to the background (hard limit
     30 minutes) and returns a session id; background sessions hold no file
     lease, so files stay readable and editable. Commands that declare
     `resources` keep exactly those leases. `pip_install` installs into the
     project's own `.venv`, never into the interpreter Verna runs on.
   - Services (`tools/services.py`): `run_command` with `ready="port:5173"` or
     `ready="log:<regex>"` returns as soon as a dev server or watcher is ready.
     While this turn's background commands run, each later tool result carries a
     compact `services` field only when something new happened: new
     error/warning lines (at most 8 per command) and exit codes. The model never
     has to spend a round polling; the TUI's Glance lists running services.
6. **Permissions.** `tools/registry.py` (`requer_confirmacao`) marks risky calls,
   and `tools/permissions.py` applies the level (table below). Approvals go to
   the client that owns the task. A declined call is final, and the same call
   cannot be repeated in that turn.
7. **Results.** Every result is
   `{result_version: 1, ok, status, data, error}`. `error`, `blocked`,
   `declined`, `cancelled`, `timeout`, `conflict` and `incomplete` are not
   success. Each call is written to the action log. A failed result carries
   its output once (in `data`) and a short reason in `error.message`.
8. **Completion gates.**
   - Normal chat allows up to 40 tool rounds. A premature final answer gets
     repair prompts.
   - Every turn ends with an evidence ledger (`App/evidence.py`) built from
     facts only: files changed since the turn's first change, test and artifact
     receipts (and whether they cover the current files), commands and their
     failures and failed changes. Print JSON includes the same ledger. Auto
     recognizes direct creation requests such as `Create a.txt and b.txt` or
     `Crie "relatório final.md"`. For other multi-file work use the optional
     `update_plan.outputs` array of project-relative paths before editing.
     Entries accumulate across plans and restarts. The task panel distinguishes
     named outputs from a count of changed files. Open-ended requests still
     need human judgment about scope.
   - Test receipts (`tools/test_receipts.py`): any recognised test command run
     through `run_command` (`python -m pytest`, `pytest`, `python -m unittest`,
     `npm`/`pnpm`/`yarn test`, `cargo test`, `go test`, `dotnet test`,
     `node --test`...) yields a receipt with its exit code, parsed counts and the
     project's file hashes when it ran (an edit afterwards makes it stale).
     Help, collection and dry-run commands do not count. A successful exit
     needs evidence that tests ran. A filtered command records selected tests.
     A recognized full suite supplies language-specific project evidence.
     Only `run_tests` records which files were actually exercised. A passing
     suite cannot clear a failed export or a timed-out command.
     The ledger and Auto use the same freshness and coverage assessment.
   - `expect` on `run_command`/`execute_code` (`exit_code`, `contains`,
     `not_contains`, `tests_pass`) is checked on completion, including the final
     poll of a background command. Lost output prevents a positive output check.
   - Speculative finish: in chat, a `concluir_tarefa_autonoma` call placed after
     other calls in the same response ends the turn with its summary only if all
     of them succeed (expectations included); otherwise it is discarded and the
     model sees the results. That saves the last model round of a task.
   - Auto checks changed files and expected outputs at completion. Use
     `verify_artifact` for documents, binaries and deletions. A failed assertion
     stays open across restarts until the same assertion passes. A weaker check
     cannot clear it. The final decision, ledger and checkpoint share the same
     snapshot. A Stop hook forces a fresh check.

### Permission levels

| Level | Behaviour |
|---|---|
| Read-only | Anything that writes or executes is refused without a dialog |
| Ask (default) | `write_file`, deletes, commands, code, `run_tests` and downloads ask. `file_ops` edits inside the active project run freely |
| Trusted project | File changes and commands inside the active project (or the terminal's session folder) run without a dialog |
| YOLO | Everything is approved automatically, with no exceptions (`full_access`, its old name, still works) |

Auto keeps Ask and Read-only. Trusted project falls back to Ask without a
trusted workspace. To allow broader access for one desktop run, enable Auto,
then select YOLO in the chat bar. That choice resets after sending. A saved
Read-only setting still applies. Resuming uses the stricter of the original
task ceiling and the current setting. Tasks without a recorded ceiling default
to Ask or lower. Gmail and webhook triggers remain capped at Ask.

For user-started Auto runs, a call requiring approval returns a pending ID
without executing. The model can continue independent work and group the
remaining IDs with `request_access`. It can drop unnecessary actions with
`unneeded_ids`. Each approval covers one retry with identical arguments.
Required requests that expire or are declined leave the run incomplete.
Only the decision history survives a restart. The model must request fresh
approval for any remaining action.

Trusted project is a prompt policy. Commands can still access resources
outside their working directory under your operating system account.

At ask and trusted project, changes to Verna's own source, `VERNA.md`,
skills and config still ask: file tools by target path, and commands or code
that run in the Verna folder or name it, even with a grant.
Below yolo, reading secrets asks at every level: Verna's data folder,
`~/.ssh`, `~/.aws` and similar stores, browser profiles, `.env` files and
key/credential files (and list/glob/grep rooted at the home folder).

Once untrusted content or secrets are in the conversation (a web page, search
results, MCP output, a file outside the project, a secret read), it is *tainted*:
fetching or opening a URL nobody showed it (not in the user's message, a search
result or a page already read) asks, since a composed URL can carry data out, and
clipboard writes ask (except at yolo). Before that, nothing could have instructed the model.

In regular project and terminal chat, `request_access` lets the model list the
commands (program + subcommand), extra write folders and sites it needs. The
user approves the list in one dialog and calls inside it run without asking for
the rest of the conversation. Code execution, deletions, secrets and Verna's own
files are never covered.
"Allow in this conversation" covers what the approval hint names: the command's
program and subcommand in that folder (chained shell text only verbatim), any
code of that language in that folder, one site's pages, or writes in one folder.
Discord never gets approvals: calls that need confirmation are declined. The
global level is changed only in **Configurações → Permissões**.

### Command sandbox (Windows)

Optional and off by default. When on, every `run_command`, `execute_code` and
`run_tests` process starts through `tools/write_sandbox.py`, which runs it with a
*write-restricted* copy of Verna's own token (the technique the Codex CLI uses
unelevated): Windows then allows a write only where the folder's ACL also grants
one of the token's restricting SIDs.

- Writable: the command's folder (normally the project; a subfolder of an
  already granted project uses the project's grant), a private temp folder that
  `TEMP`/`TMP` point to, and any extra folders you allow. Each folder gets its own
  random capability SID, granted once with `icacls`, so a command in one project
  cannot write another.
- Refused as a command folder: a drive root, the home folder or its parents,
  system folders (`Windows`, `Program Files`, `ProgramData`).
- Not contained: reads, the network, the clipboard and desktop, and places whose
  ACL lets Everyone write. Permission dialogs work as before; this is a second
  layer under them.
- Fails closed: before the first contained command (and after a Windows or
  Python update) a self-test proves that a write outside a granted folder is
  denied and one inside is allowed. If it cannot, commands are refused with a
  `blocked` result instead of running uncontained.

```powershell
python -m tools.write_sandbox check            # run the self-test
python -m tools.write_sandbox on               # turn on (only if the self-test passes)
python -m tools.write_sandbox allow D:\cache   # another writable folder; disallow removes it
python -m tools.write_sandbox status | off
```

Results of contained commands carry `"sandbox": "writes limited to cwd"`, so an
"Access is denied" on a write outside the project is expected, not a bug.

### Hooks

Commands you configure to run at points of a turn, with the protocol Claude
Code and Codex use, so hooks written for them mostly work. They live in one
global file, `config/hooks.json` (git-ignored; `VERNA_HOOKS_CONFIG` overrides),
never in a project folder: a cloned repository cannot plant code that runs.

| Event | Gets (JSON on stdin) | Can |
|---|---|---|
| `PreToolUse` | `tool_name`, `tool_input` | block the call before it runs |
| `PostToolUse` | also `tool_response` | add feedback to the result (`hook_feedback`) |
| `UserPromptSubmit` | `prompt` | block the message (no model call) or add context, marked as data |
| `Stop` | `last_assistant_message`, `verification`, `evidence` (files changed, commands, tests), `stop_hook_active` | send the model back to work, at most twice per turn |

Every payload also has `hook_event_name`, `cwd`, `conversation_id`, `agent_id`
and `mode`. Exit code 2 blocks, with stderr as the reason; exit 0 may print
`{"decision": "block", "reason": ...}` and/or `additionalContext` (top level or
under `hookSpecificOutput`). Any other exit code or a timeout is logged as a hook
error and never blocks. Hooks only block or add context; they never grant a
permission. `matcher` is a regular expression that must match the whole tool name
(empty or `*` matches all). Prompt and Stop hooks do not run for subagents.

```json
{"hooks": {
  "PreToolUse": [{"matcher": "run_command|execute_code",
                  "hooks": [{"type": "command", "command": "python C:\\hooks\\guard.py", "timeout": 30}]}],
  "Stop": [{"hooks": [{"argv": ["python", "C:\\hooks\\tests_ran.py"]}]}]
}}
```

`command` runs in PowerShell (`/bin/sh` elsewhere); `argv` runs directly.
`timeout` is 1–600 seconds (default 60).

### Repo map and explore

Two loadable tools for working in unfamiliar code without filling the context:

- **`repo_map`** returns a ranked outline of a folder: the definitions other files
  use most (Python via `ast`; JS/TS, Go, Rust, Java/Kotlin/C#, Ruby and PHP via
  patterns), ranked with PageRank over references and imports, like Aider's repo
  map. `focus` (files or names) pulls the ranking toward what the task is about;
  `max_chars` bounds the output. Results are cached by file size and mtime.
- **`explore`** runs a read-only subagent with its own context: it gets
  `file_ops`, `repo_map` and `read_pdf`, investigates a question, and only its
  findings (with the steps it took) come back to the main conversation. It cannot
  write, run commands, ask for approval or start another subagent; secret reads
  are declined, untrusted reads taint the parent, and stopping the turn stops it.
  On llama.cpp its requests are snapshotted separately (`<conversation>~explore`),
  so the main conversation's cache survives.

### Undo (Changes)

- Before eligible `file_ops` write/append/edit/delete and `write_file` calls,
  Verna stores the originals in the workspace database. Limits are 10 MB per
  file and 100 MB per task.
- Restoring works per task and per file, keeps conflicts with later edits, and
  reports the result for each file.
- Undo also tracks supported directory creation, moves, renames and selected
  single-file deletions (`rm` or Python `Path.unlink`). It uses the saved working
  bytes even for Git-tracked files. Arbitrary commands, links, permissions,
  created parent folders and external effects remain outside this guarantee.
- Deleting a desktop chat also deletes its undo originals. The confirmation
  explains that task records, summaries and project files remain.
- The model cannot trigger undo. Only the user can, from the desktop Changes
  panel or the terminal's `/undo`.

### Post-edit checks

After a successful edit of a `.py`, `.js/.mjs/.cjs` or `.json` file,
`tools/post_edit_check.py` runs a one-shot checker:

| File type | Checker |
|---|---|
| Python | Ruff (syntax errors, undefined names; milliseconds), from `requirements.txt`; pyright only when Ruff is missing |
| JavaScript | `node --check` |
| JSON | a JSON parse |

The tool result gains `diagnostics` with only the errors the edit
**introduced**. They are compared by rule and message against a baseline taken
before the edit, so pre-existing errors are only counted. A missing or slow
checker (15 s limit) reports `unavailable` / `timeout` and never fails the edit.

### Memory, history and continuity

- Personal memory is global. It holds only durable facts the user shared, and
  you can edit or delete entries in the **Memórias** panel. Embeddings run on
  CPU. Reindex after changing the encoder, because vectors from different
  encoders are never compared.
- `conversation_history` searches and pages other chats. Automatic retrieval
  stays inside the current project.
- `task_checkpoint` keeps the request, corrections, plan, decisions, pending
  work, artifacts and verification obligations for each task. Test receipts are
  never trusted after a restart.
- `action_history` reads the real past results by id. Nothing is replayed.

### Skills

- Skills are `skills/<name>/SKILL.md` (or `skills/<name>.md`) with an optional
  header of three one-line keys. Names use lowercase letters, digits, `_` and
  `-`, up to 64 characters.
  - `description:` (up to 200 characters, starting "Use when …") is what the
    model sees when a skill is routed to it or in `skills(action='list')`.
  - `when:` takes up to 24 comma-separated phrases. Typing a matching message
    shows a "Sugestão" chip.
  - `auto: true` activates the skill on a match in any channel.
- No catalog rides in the prompt (it changed the system prompt on every skill
  edit). `tools/skill_router.py` scores each message against every skill's
  `when:` phrases and, for messages of 4+ words, local embeddings of its
  description (vectors cached in `DATA_DIR\skill-vectors.json`; word matching
  only if the encoder is missing or slower than 2 s). At most two skills above
  the threshold become one user-role hint right before the request.
- Limits: `skills(action='list')` shows 128 skills, each file holds up to 24000 characters,
  and at most 4 skills (60000 characters total) are active at once. Activating
  another releases the least recently used.
- Activate with `@name` (`@skill:name` when a tool has the same name),
  `/skill name task`, or by the model with `skills(action='read')`. Release with
  `/skill off`, `/skills off`, the chip's ✕, or by the model.
- Activation is per conversation and does not survive a restart. Instructions
  enter the conversation where the skill was activated, never the system
  prompt, so the prompt cache stays valid.
- Skills load only from this app folder. They grant no tools or permissions,
  and their scripts never run on discovery. New or edited files are picked up
  on the next request.
- Notable skills:
  - `verna-app` and `verna-integrations`: facts about Verna itself, read
    before changing its source or setting up integrations.
  - `create-tool`: the only supported way to create or edit tools in
    `tools/generated/`.
  - `writing-skills`, `writing-plans`, `review-code`, `systematic-debugging`,
    `research-planner`, and a `threejs-*` game suite.

### Learning with approval

`App/learning.py` suggests lessons from two sources:

- After a message that looks like a correction.
- Every 10 completed turns, in a background review.

Both ask the model with a different prompt, so they run only after 10 minutes
without activity (and never while anything is generating). With llama.cpp the
chat's cache is not lost: the slot is snapshotted before the review and restored
after. The wait is for the single GPU (a review decodes up to ~700 tokens, which
would hold up the next message) and for Strata, which keeps no snapshots.

A suggestion can be a **fact** (saved to memory), a **preference** (added to the
"approved preferences" block of the system prompt), or a **skill** (written to
`skills/<name>/SKILL.md`). Skills are suggested only after a task with at least
5 successful tool calls. Suggestions wait in the **Aprendizado** panel, can be
edited, and apply only after approval. At most 30 can be pending.

### Routines, event triggers and reminders

- **Reminders**: an exact time or a relative delay, with optional repetition.
  Verna sends a Windows notification and an in-app alert, with done / snooze /
  reschedule. Overdue reminders are delivered once when the app reopens.
- **Routines**: once, interval or weekly. Each run gets its own conversation.
  Missed runs are flagged for manual recovery (**Executar uma vez**). There is
  no Windows startup service.
- **Event routines** (`schedule=event`, `App/event_triggers.py`) fire on:
  - a settled file in a folder (`pattern`);
  - new Gmail matching a query;
  - a local webhook on 127.0.0.1 (URL and secret shown in **Rotinas**);
  - a system event: `process_started`, `process_stopped`, `usb_inserted`,
    `battery_low` or `unlocked`.

  Each routine has a cooldown. Event data reaches the model as untrusted data,
  and Gmail and webhook runs are capped at the **ask** level.

All of these need the desktop app open or minimized.

---

## Integrations

Having a tool does not prove the account behind it is configured. Live behaviour
always needs a real check.

### MCP servers

Verna is an MCP **client**, not a server. It supports local **stdio** processes
and **Streamable HTTP** servers. Sessions stay open while the app runs.

1. Run `.\.venv\Scripts\python.exe -m pip install -r requirements-mcp.txt`.
2. Open **Configurações → MCP**, paste the server JSON, save, then click
   **Conectar e listar ferramentas**. You can also edit `config/mcp.json`
   (git-ignored); see `config/mcp.example.json`.

```json
{
  "mcpServers": {
    "my-server": {
      "command": "C:/path/python.exe",
      "args": ["C:/path/server.py"],
      "env": {"API_KEY": "${MY_API_KEY}"},
      "timeout": 60
    },
    "remote": {
      "url": "https://example.invalid/mcp",
      "headers": {"Authorization": "Bearer ${MCP_TOKEN}"},
      "enabled": false
    }
  }
}
```

- `cwd` is optional. Verna never runs the command through a shell. For Node
  servers, use `npx` (or the full path to `npx.cmd`).
- `${VAR}` references must exist in Verna's own environment. Restart after
  changing them. Prefer variable references over literal secrets, because
  `config/mcp.json` stores what you save as plain text.
- Saving in the UI closes existing sessions. The next call reconnects. Servers
  never start when the app opens.
- The model loads the `mcp` tool, then calls `list_servers` → `list_tools`
  (exact names and schemas) → `call_tool` with `server`, `tool` and
  `arguments`. Arguments are validated against the server schema.
  `list_tools` and `call_tool` go through normal approval, because they can
  start a process.
- Timeouts are 1–600 s (default 60). Calls are never retried automatically, and
  cancelling does not undo server-side effects.
- Supported: **tools** only. Not yet supported: resources, prompts, legacy SSE
  and interactive OAuth. Remote servers can use configured headers.

### Discord

Optional and off by default (`App/discord_service.py`).

1. Run `pip install -r requirements-discord.txt`.
2. Create a bot (not a user token). Install it with the `bot` OAuth2 scope and
   grant View Channel, Send Messages, Read Message History, and Send Messages
   in Threads.
3. In the shell that launches Verna, set `VERNA_DISCORD_ENABLED=1` and
   `DISCORD_BOT_TOKEN` from your secret store, then start the app. `.env` is
   not loaded. Restart after any change.

How it behaves:

- Any human who directly mentions the bot in an accessible server channel or
  thread can use it. DMs, bot messages, empty prompts and role/everyone
  mentions are ignored.
- It needs only the Guilds and Guild Messages intents. Message Content is not
  required.
- History is isolated per server, channel or thread, and author: the last 40
  messages per key, in `.runtime/discord/history.sqlite3`. Speakers are
  identified by stable user IDs, and nobody is assumed to be Hiro. Personal
  memory and cross-chat retrieval are off.
- Allowed tools default to `web_search,fetch_page,get_weather,calculate,text_utils,time_flow`.
  Override them on the host with `DISCORD_ALLOWED_TOOLS`; an empty value
  disables all tools. Remote users cannot change this list. Actions that need
  confirmation are declined.
- One worker serializes requests. Shutdown sets the bot offline before the
  window closes. A forced kill can leave stale presence.

### Android: Verna Remote

`android/` contains a native Android 8+ app (`com.verna.remote`, version
2.2.0). It controls the running PC: models, tools and data all stay on the PC.

- On the PC, open **Configurações → Celular Android** and choose **Ativar via
  Tailscale** (the PC's Tailscale IPv4) or **Ativar na rede local**. Both use
  HTTP port **8765**. In the app, enter the address (a bare IPv4 is completed)
  and the key.
- Use only a trusted network or a private VPN. Never forward the port on the
  router. Allow TCP 8765 only on the private interface if the firewall blocks it.
- The secret is stored in `DATA_DIR\mobile.json` on the PC and in the Android
  Keystore on the phone. Access lasts for the session only. Revoking the key
  invalidates all clients.
- Features: chat with streaming, thinking and autonomous mode; interrupt;
  approvals; model selection; conversations and projects; tasks; attachments
  (25 MB); file previews; PC screen capture; voice transcription on the PC;
  inference status; reconnect.
- Battery: the app only talks to the PC while it is open, and it waits for the
  phone's network instead of retrying while offline. With **Acompanhar em segundo
  plano**, the phone sends one request that the PC holds until an alert changes
  (for up to 18 s) through `/v2/alerts?wait=<digest>`. An older PC version
  is polled every 10 s, slowing to 30 s while nothing changes. Battery saver
  turns off animations and redraws streamed text less often.
- Desktop only: the model library and paths, advanced inference settings, MCP
  setup, and file restoration (Changes).
- Build with JDK 21 and Android SDK 36 (build-tools 36.0.0):

```powershell
Push-Location android
.\gradlew.bat assembleDebug lintDebug
Pop-Location
# APK: android\app\build\outputs\apk\debug\app-debug.apk
.\.venv\Scripts\python.exe -m unittest tests.test_mobile_server tests.test_mobile_frontend -v
```

Phone and network behaviour needs a check on a real device.

#### Signed Android releases

Keep the release keystore and recovery information backed up offline. Protect
the GitHub environment `android-release` with main-only deployment and reviewer
approval. Set its secrets `ANDROID_KEYSTORE_BASE64`, `ANDROID_KEY_ALIAS`,
`ANDROID_STORE_PASSWORD` and `ANDROID_KEY_PASSWORD`. Set its variable
`ANDROID_CERT_SHA256` to the lowercase SHA-256 fingerprint of the release
certificate without separators. Check this value independently before use.

Set the repository variable `ANDROID_RELEASES_ENABLED=true` only after setup.
The tests workflow on main calls the release workflow after all jobs pass.
It reads the previous published APK, increments its version code, verifies
the signer before and after signing, and checks that main still points to the
tested commit. A missing or ambiguous previous APK stops publication.

The first release accepts the known debug signer at `9a35e34` for migration.
Existing debug installs have different keys. Save any local settings and
ensure you can pair again before uninstalling the debug app. Reinstalling
erases local app data. Install the release APK and pair again. Subsequent
release upgrades require the same release key.

### Gmail

`tools/generated/gmail_manager.py` handles list, read, send, reply,
attachments and download_attachment. It uses a Google **Desktop OAuth** client
JSON at `%USERPROFILE%\.verna\credentials.json` (or `gmail_credentials.json`,
or `credentials_path`). The token goes to `gmail_token.json` (or `token_path`).
The first use opens the browser to authorize. Every call asks for confirmation.
The `check-mail` skill and Gmail event routines build on this tool.

### Spotify

`tools/spotify.py` uses OAuth **PKCE**, so there is no client secret.

1. Create an app at developer.spotify.com/dashboard and copy its **Client ID**.
2. Add the exact redirect URI `http://127.0.0.1:8888/callback` (an IP, not
   `localhost`).
3. Set the user environment variables:

   ```powershell
   [Environment]::SetEnvironmentVariable("SPOTIPY_CLIENT_ID", "<client id>", "User")
   [Environment]::SetEnvironmentVariable("SPOTIPY_REDIRECT_URI", "http://127.0.0.1:8888/callback", "User")
   ```

4. Restart Verna and ask for Spotify devices. The browser opens to authorize,
   and the token is saved to `DATA_DIR\spotify_pkce_token.json`.

How playback works:

- Playback needs Premium and an active device.
- The tool reports `playback_verified: true` only after it sees the requested
  track playing. API acceptance alone returns `incomplete`.
- On the desktop client, single tracks play through their album with an offset.
  This works around a client bug where a plain URI list stops playback.

### Web search

`web_search` asks `ddgs` in `auto` mode, which spreads the query over several
engines (Bing, Google, Yahoo, DuckDuckGo), then falls back to Wikipedia. Neither
needs a key or a local server. `image_search` uses DuckDuckGo, then Bing.

### FFmpeg and browser

- `analyze_video` samples 1–12 frames with FFmpeg. It looks for `VERNA_FFMPEG`,
  then `ffmpeg` on PATH, then the binary bundled with `imageio-ffmpeg`. It does
  not transcribe audio.
- The `browser` tool uses Playwright's own headless Chromium, never the user's
  logged-in browser.
- `desktop_open` opens URLs in Edge/Chrome. `VERNA_BROWSER_EXE` picks the
  executable.

### Voice

- **Dictation**: records up to two minutes and transcribes locally with
  faster-whisper on CPU. You review the text before sending.
- **Hands-free** (opt-in, off by default): say "Verna" or press **Ctrl+Alt+V**,
  then speak. A tiny Whisper model spots the wake word. Answers are spoken with
  **Piper** neural voices (Brazilian Portuguese and US English), downloaded to
  `DATA_DIR\piper-voices` on first use. Playback can be interrupted
  (barge-in), and a short follow-up window accepts a reply without the wake word.
  On Linux the shortcut goes through the GlobalShortcuts portal (see
  [Linux desktop app](#linux-desktop-app)).

---

## Development

### Validate

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
.\.venv\Scripts\python.exe -m compileall -q App tools tests
.\.venv\Scripts\python.exe -m pip check
```

Run a single module with
`.\.venv\Scripts\python.exe -m unittest tests.test_local_host -v`. Pyright comes
from `requirements-dev.txt`.

The serial run uses one core. To spread the suite over every core instead:

```powershell
.\.venv\Scripts\python.exe bin\parallel_tests.py
```

Each test module runs whole in its own process, loaded as `unittest discover`
loads it, so module-level patches behave as in a serial run. Modules that were
slowest last time start first (timings in `.cache\test-durations.json`). Name
modules or globs to run a subset (`bin\parallel_tests.py test_engine "test_tui_*"`),
or use `-p PATTERN`, `-j N` (default: CPU count), `--timeout SECONDS` per module
and `-v` for full tracebacks. The summary lists every failing test id with its
module and worker, and the exit code is non-zero on any failure. Per-module logs
stay in a temp folder after a failed run.

### Test conventions

- Tests use `unittest` (discoverable by pytest too), with temporary databases
  and folders. Never touch the real data folder or real accounts.
- Tests must not follow the user's backend choice. End every test module that
  can reach inference with:

  ```python
  from tests.inference_isolation import isolate_module
  isolate_module(globals())
  ```

  This points `VERNA_INFERENCE_CONFIG` at a missing file for each test, so the
  dispatcher defaults to llama.cpp. A Strata test sets the variable itself
  after `setUp`.
- Frontend and browser tests (`test_frontend_*`, `test_browser_*`,
  `test_mobile_frontend`, …) drive real Chromium, so they need
  `playwright install chromium`.
- TUI tests drive Textual headlessly (`App.run_test()` / Pilot) and assert on
  text. The integration tests run a real `Session` → `HostClient` →
  `LocalHost` against a fake engine.
- Behaviour changes need a meaningful test that exercises the changed code.
  Compiling is not enough.
- Simulated transports prove neither real-model quality nor external effects.
  The interactive terminal, the phone and live accounts need manual runs.

Linux Python 3.13 and Windows Python 3.14 use `requirements-ci.txt` as
constraints for release tests. Linux also runs against the newest versions
allowed by the requirements. To measure filesystem scanning without inference,
run `python experiments/verification_scan_bench.py`. It prints scan counts,
scan time and total time for three turns each with zero and 5,000 extra files.

### Real-model evaluations

`experiments/prompt_reuse_bench.py` replays a scripted multi-turn session with no
model and reports how much of each request llama.cpp would have to re-read
(lower is better; `tests/test_prompt_reuse.py` keeps it append-only).
`experiments/harness_power_smoke.py` runs a smoke task, and
`experiments/harness_task_eval.py` (`--list`, `--repeats N`) runs graded tasks.
The graded suite includes a failed artifact check followed by a repair and a
second check, with an archived copy that must remain unchanged.
Both scripts use the configured local model and write reports to the git-ignored
`output/`. A report should record the suite and revision, model, settings,
repeats, traces and whether it was real or simulated. Do not compare runs from
different suites or prompts as if they were controlled experiments.

### Night shift

Replays your own finished tasks against the current harness while the GPU is idle
(`App/night_shift.py`), so prompt and harness changes are judged on real work:

- `/keep [note]` in the TUI saves the conversation's last finished task as a case
  in `DATA_DIR\replays\cases\`: the request, the git repo and commit, the files
  it changed (from the evidence ledger), their final hashes and the project's
  test command (pytest, unittest or `npm test`). It refuses outside a git repo or
  without a test command, and marks the case uncertain when the start commit
  cannot be recovered.
- `verna --replay [--limit N] [--case ID]` runs each case in a temporary git
  worktree at its commit. Model tools and grading run in separate processes
  with temporary data folders and write restrictions. Linux requires bubblewrap
  with user namespaces. Windows uses a self-tested restricted token. Failure
  to start either worker stops grading. Only replay trusted repositories.
  The worker can still read host data, contact the inference server and use
  network resources. On Windows, locations writable by Everyone can also
  remain writable. Each run writes a report to
  `DATA_DIR\replays\reports\` (pass/fail, seconds, model rounds, output tokens,
  tool failures, Verna revision). A pass requires a completed replay, actual
  passing tests, a reliable starting commit, matching outputs and no extra
  paths or grader changes in the Git worktree delta. Git-ignored files and
  untracked caches are outside that comparison. A different valid implementation
  can be inconclusive. Crashes are errors.
  `verna --replay --help` prints the `schtasks`
  command to schedule it nightly; Verna schedules nothing itself.
- The TUI home screen shows the newest report once, compared with the previous one.

### Documentation map

| File | Audience and role |
|---|---|
| `README.md` | Humans: this overview of the whole project |
| `VERNA.md` | The model: compact operating rules loaded into every turn's system prompt by `App/harness.py` (40000-character limit; keep it small to leave context room) |
| `skills/` | On-demand procedures for the model. `skills/verna-app` and `skills/verna-integrations` hold app internals and setup facts so `VERNA.md` stays lean. `skills/README.md` explains the format |
| `DESIGN.md`, `PRODUCT.md` | Desktop UI design system (tokens, typography, components) and product context, for UI work |

Documentation is not proof: check the owning source before changing behaviour.
Never put tokens, credentials or private chat exports in code, references,
project instructions or docs.
