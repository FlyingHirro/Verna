# Verna full-screen terminal app (TUI) — design

Date: 2026-11-23 · Status: approved by Hiro (2026-11-23)

## Intent

Hiro wants `verna` to open as its own full-screen app inside the terminal, like
OpenCode: a big block-letter **VERNA** title on launch, a polished layout, and
more "power tools" than today's inline REPL. References: OpenCode's TUI (home
screen with logo and input box; chat screen with tool blocks, thinking line,
side panel, `ctrl+p commands`) and Hiro's own "OX-HARNESS" mockup (logo, input
box with mode/think dropdowns, footer with folder · model · ctx).

## Goals

1. `verna` opens a full-screen Textual app: home screen with the VERNA logo,
   input box and hints; chat screen once a conversation starts.
2. Looks polished on Windows Terminal, the PowerShell console and the VS Code
   terminal, in a dark default theme, with a light theme available.
3. Every capability of today's CLI stays reachable (models, effort,
   permissions, skills, tools, resume, autonomous, deep, `@file`, `!cmd`,
   approvals, menus, failover, queued state).
4. Adds power tools (below) surfaced through a Ctrl+P command palette.

## Non-goals

- Replacing print mode: `verna -p` stays exactly as it is.
- Removing the inline REPL: kept as `verna --inline` (fallback for terminals
  where a full-screen app misbehaves).
- Changing the engine, local host protocol, Session or failover logic beyond
  small additions the new screens need (listed below).
- Images/inline media, LSP, cost tracking, mouse-only features.

## Anti-goals

- Losing any safety behaviour of today's CLI: approvals must show tool,
  action, target and preview; Esc must cancel through `Session.cancel()`;
  failover must keep working.
- A UI that freezes while the model streams (all host I/O off the UI thread).
- Portuguese or unexplained text in the CLI (English only, as before).

## Approaches considered

- **A. Textual — chosen.** Purpose-built TUI framework: command palette,
  Select dropdowns, scrolling views, Markdown with highlighted code, themes,
  mouse. Built on `rich` (already used). One new dependency (`textual`).
- B. `prompt_toolkit` full-screen. No new dependency, but every widget and the
  palette would be hand-built; slower to make look good.
- C. Separate Go/Node TUI over the local host (OpenCode-style). Adds a second
  toolchain and language to maintain. Rejected.

Hiro picked A.

## Design

### Architecture
- New package `App/tui/` (Textual app, screens, widgets, theme CSS). It talks
  only to the existing `App.cli.session.Session` (+ its `HostClient`) — the
  same object the inline REPL uses. Session callbacks arrive on Session's turn
  thread and are forwarded to the UI with Textual's thread-safe
  `call_from_thread`; approvals/menus block the turn thread until the user
  answers in a modal (same contract as today).
- `App/verna_cli.py`: interactive mode launches the TUI by default;
  `--inline` launches the existing REPL; `-p` unchanged. Engine stdout
  isolation (log file) stays as it is.
- `requirements.txt` gains `textual` (pinned range).

### Home screen (no conversation yet, or `/new`)
- Centered **VERNA** logo in block letters (hand-made pixel font like
  OpenCode's, two-tone: `VER` dim, `NA` bright — or a single brand colour;
  theme decides). Shrinks to a one-line wordmark when the terminal is too
  narrow/short.
- Input box under it with placeholder `Ask anything… "Fix the failing tests"`.
- Line under the input: `<Mode> · <model> · <backend>`.
- Hints right-aligned: `tab modes   ctrl+p commands`.
- A rotating tip (`● Tip  Type @ to attach a file`), from a fixed list.
- Footer: `<folder>:<git branch>` left, `verna <version> · engine: desktop|this
  terminal` right.

### Chat screen
- Scrolling transcript:
  - user messages in a left-bar block;
  - Verna's answers as streamed Markdown (code highlighted);
  - thinking as a one-line `Thinking…` with spinner, collapsing to
    `Thought for Ns` (expand with a click or Ctrl+T);
  - tool calls as compact lines (`→ Read src/app.py`, `✱ Grep "x" (2 matches)`),
    commands/outputs and diffs as bordered blocks with the result, failures in
    red with the reason; Ctrl+O / click expands full output;
  - `update_plan` as a checklist block; queued/waiting as an inline status.
- Input box pinned at the bottom (multi-line; Enter sends; Shift+Enter /
  Ctrl+J / Alt+Enter newline), with the `<Mode> · <model>` line inside it.
- Footer: spinner + `esc interrupt` while busy; `ctx <used>/<max> (<pct>%) ·
  <tok/s>` ; `ctrl+p commands`.
- Side panel (shown automatically when the terminal is ≥ 120 columns, toggled
  with Ctrl+B): conversation title, context used/max and %, model + backend,
  effort, permission level, engine owner, active skills, current plan,
  files changed this session, folder:branch, version.

### Modes (Tab cycles, like OpenCode's agents)
- **Chat** — normal turn.
- **Auto** — autonomous task (`/auto`).
- **Plan** — read-only: sends the turn with permission `read_only`
  (Verna can inspect and propose, never write/execute).
- Deep research stays a toggle (`ctrl+d` / palette) applying to the next
  message, shown as a badge.

### Power tools (Ctrl+P palette lists all; each also has a slash command)
1. **Model / effort / permission pickers** — dialogs with the current value
   marked (llama.cpp GGUFs or Strata presets per backend).
2. **Sessions** — searchable list of this folder's conversations (title, last
   activity, messages); open, rename, new.
3. **File picker** — `@` opens a fuzzy finder over the folder (git-ignored and
   dependency folders skipped); selected files attach.
4. **Skills browser** — list with descriptions, toggle active.
5. **Undo** — `/undo`: restore files changed by the last (or a chosen) turn of
   this conversation, with a per-file confirmation list — reuses the desktop's
   Changes feature (`App/file_undo.listing/restore`) through a new host route.
6. **Changes** — `/changes`: files modified in this conversation with diffs.
7. **Copy / export** — `/copy` last answer to the clipboard; `/export` the
   conversation to a Markdown file in the folder.
8. **Shell** — `!cmd` runs in the folder; output shown as a block and offered
   as context for the next message (as today).
9. **Themes** — `/theme`: Verna dark (default), light, high-contrast.
10. **Keys** — `?`/F1 shows all key bindings.
11. Status toasts for model switched, reconnected, request expired, queued.

### Host additions (small)
- `GET /v1/changes?client_id=` → files changed per task in the client's
  conversation (from `file_undo.listing`); `POST /v1/undo {client_id, task_id,
  paths}` → `file_undo.restore` result per file. Desktop-only rule "the model
  cannot run undo" still holds: this is a user action from the terminal.
- `GET /v1/state` adds git branch of the client folder (or the TUI reads it
  locally with `git rev-parse --abbrev-ref HEAD`; builder's choice).

### Keys
Enter send · Shift+Enter / Ctrl+J / Alt+Enter newline · Esc interrupt (twice
gives up, as today) · Ctrl+C on empty input twice / Ctrl+D quit · Tab mode ·
Ctrl+P palette · Ctrl+B side panel · Ctrl+T thinking · Ctrl+O expand last tool
· Ctrl+L sessions · Ctrl+K model · PageUp/PageDown scroll · F1 keys.

**Risk:** Textual reads Windows console input itself; Shift+Enter may arrive
as plain Enter (the same problem fixed for prompt_toolkit). The builder must
verify Textual's Windows driver and, if needed, patch it the same way
(Shift state from the console input record). Ctrl+J/Alt+Enter remain
fallbacks.

### Testing
- Textual's `App.run_test()` / Pilot drives screens headlessly: home screen
  renders the logo and hints; sending a message streams into the transcript;
  tool/thinking/plan blocks render from real host event shapes; approval and
  menu modals answer correctly; Esc calls `Session.cancel()` once; palette
  commands dispatch; mode cycling sends the right flags (Plan ⇒ read_only);
  pickers/sessions/undo/changes call the right host routes; side panel
  toggles; narrow terminal shows the compact wordmark.
- Integration test through a real `Session` → `HostClient` → `LocalHost` →
  Mock engine (like the existing REPL integration test).
- Snapshot tests (`pytest-textual-snapshot` is pytest-only; use plain
  `app.export_screenshot()` text assertions under unittest instead).
- Manual run in the three Windows terminals with a real model.

## Decisions after the builder check (controller's calls)

- **Context and speed data.** The engine already streams `text` events with
  `kind: 'context'` carrying `used`, `maximum` and `rate` (the inline REPL
  uses them). The footer/side panel read those; before the first turn they
  show `ctx —/<max from /v1/state>`. No engine change.
- **Diffs for `/changes`.** `GET /v1/changes` computes a unified diff on the
  host between the stored original (from `file_undo`) and the current file,
  capped (e.g. 200 lines per file, text files only). Binary, too-large or
  `unavailable` entries list path + state only.
- **Plan mode is per turn.** Plan sends that turn with `read_only` through a
  new optional per-turn `permission` override on `Session.run_turn`; the
  session's own level (picker, side panel) is unchanged. Modes are mutually
  exclusive: Chat, Auto, Plan.
- **Slash commands reuse `App/cli/commands.dispatch`** with a TUI
  `ReplContext` whose `pick` opens a Textual modal and whose text output goes
  to the transcript, so `/model`, `/resume`, etc. behave as in the inline REPL.
  The palette lists the same command table plus the TUI-only actions. A test
  checks every command in `commands.COMMANDS` is reachable from the palette.
- **Lifecycle.** Quit while busy ⇒ `Session.cancel()`, then close Session and
  connection (pending approval answered "no"). Esc in an approval/menu modal
  = deny/cancel. Lost host / owner change ⇒ toast and the same reconnect path
  the inline REPL uses (factor it into a shared helper in `App/cli/`).
- **Sessions list.** Shows what `/v1/conversations` returns (title, last
  activity, id); message count only if present.
- **Textual version.** Pin the range of the version installed at build time
  (major version locked). Patching Textual's Windows input driver for
  Shift+Enter is acceptable (Hiro's requirement), with Ctrl+J/Alt+Enter as
  fallbacks; the manual check covers all three terminals.

## Left to the builder
- Exact logo glyphs/colours and theme palette (dark default, readable on
  Windows Terminal's default background); widget composition; CSS.
- Whether git branch comes from the host or is read locally (the client
  folder is always the folder).
