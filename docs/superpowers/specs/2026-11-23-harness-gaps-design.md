# Harness gaps: lean prompt, periodic learning review, post-edit checks — design

Date: 2026-11-23 · Status: draft for Hiro's approval

## Intent

Close the gaps found when comparing Verna's harness with OpenCode, Pi and Hermes Agent, keeping
what Verna already does better (code-enforced completion, local-model robustness, approval-gated
learning). Hiro dropped the large items (hook/extension API, OS sandbox). Branching already exists
(`conversation_branches`, desktop "Criar ramificação" button, mobile `branch` action) and is out of scope.

Three independent pieces, built in this order:

1. **Lean prompt** — `VERNA.md` is ~27.5k chars (~7k tokens) of every turn's prompt on a 32k context.
2. **Periodic learning review** — Hermes-style "should anything be remembered or made a skill?",
   but every result still waits for Hiro's approval.
3. **Post-edit checks** — OpenCode-style diagnostics fed back to the model right after an edit.

## Goals

- `VERNA.md` at or under ~14k chars with no loss of rules that matter on ordinary turns.
- Learning suggestions come from regular reviews, not only from messages that match the correction regex,
  and can propose new skills, not only facts/preferences.
- After the model writes or edits a `.py`, `.js/.mjs/.cjs` or `.json` file, the tool result tells it about
  **errors it just introduced**, in the same turn.

## Non-goals

- Hook/plugin API, sandbox backends, hosted model providers.
- A persistent language-server client (approach B, rejected below).
- TypeScript project checking (`tsc`), linters/style warnings.
- A CLI `/branch` command (possible later; a few lines).

## Anti-goals (failure even if it works)

- Moving a rule out of `VERNA.md` that the model needs on ordinary turns, so behaviour regresses.
- Anything learned or any skill written without Hiro's approval.
- Post-edit checks that flood the model with pre-existing errors in files it didn't break
  (Verna's own source has no pyright config and is loosely typed), or that fail/block an edit
  because the checker is missing or slow.
- The background review stealing the GPU from a live turn.

## Approaches (post-edit checks)

- **A. One-shot checkers — chosen by Hiro.** After a successful mutation, run a checker for the file type
  as an owned process and attach the result to the tool result. Reuses existing process plumbing; no
  daemon. ~1–3 s per Python edit.
- **B. Persistent LSP client (OpenCode).** Faster after warm-up and more languages, but a second
  long-lived process lifecycle to own, and the TS server isn't installed. Rejected for now.

## Design

### 1. Lean prompt

- Move these `VERNA.md` sections into a new skill `skills/verna-app/SKILL.md` (verbatim, then tightened):
  "Verna application: development and source map" and "Models, data, desktop and integrations"
  (setup/validation commands, source map table, model/config/data paths, projects/undo panel, CLI
  internals, voice, routines details, search/Gmail/Spotify/Blender, Discord, Android).
- Its `when:` triggers cover Verna-internal topics (verna, settings, configurações, llama, gguf, strata,
  modelo, discord, android, cli, painel, source, código da verna, VERNA.md …) so it auto-activates.
- `VERNA.md` keeps: scope/authority/completion, tool contracts and verification, files and commands,
  skills/browser/research/delegation, context/memory/continuity, scheduling and autonomous mode, plus
  a 3–4 line pointer: what Verna is (Windows, local llama.cpp/Strata), the application directory is
  supplied by the runtime, and "for Verna's own source, setup, models or integrations, read skill
  `verna-app` first".
- Tighten wording in the kept sections only where meaning is unchanged. Tests that assert `VERNA.md`
  content (`test_harness`, `test_confirmation_gate`, `test_project_references`,
  `test_tool_source_access`, `test_harness_task_eval`) are updated to look in the right file, not deleted.

### 2. Periodic learning review (`App/learning.py`, `App/workspace_features.py`)

- Keep the existing correction trigger unchanged.
- Add a per-conversation counter of completed user turns. Every **10** turns (my call, Hermes' cadence),
  once the turn has finished and no other turn is queued/running, run one background review over the
  last 10 exchanges (bounded excerpt, tool results summarised as name + ok/error).
- One tool-free JSON request returns up to **2** suggestions, kinds `fact`, `preference` or **`skill`**.
  `skill` = `{name, description, when, body}`; only allowed when the window contains a task with
  ≥5 successful tool calls (my call: "solved something non-trivial"). `none` is the default when in doubt.
- Suggestions go through the existing `suggest()` (dedupe, `MAX_PENDING`) and appear in the
  Aprendizado panel with the existing toast. Approving a `skill` writes `skills/<name>/SKILL.md`
  (refuse if the name exists or is invalid per `tools/skills.py` rules; size within `MAX_SKILL_CHARS`)
  and refreshes the skill catalog. The panel shows the skill body editable before approval.
- Uses the same inference queue as today's correction extraction; skipped (not retried) if the
  model is busy or unavailable. Headless CLI gets the same counter if it already routes turns through
  `_learn_from_turn`; otherwise CLI is out of scope.

### 3. Post-edit checks (new `tools/post_edit_check.py`, hooked in `VernaCore` tool execution)

- Runs after a **successful** `file_ops` write/append/edit and `write_file`, for the written path only.
- Checkers: `.py` → the venv's `pyright --outputjson <file>` (respects a project `pyrightconfig.json`
  if present); `.js/.mjs/.cjs` → `node --check <file>`; `.json` → parse with `json`. Other types: no check.
- **Only new errors are reported.** Before the first mutation of a checkable file in a turn, run the
  checker to get a baseline (cached by path + sha256; the post-edit result becomes the next baseline).
  Compare by (rule, message) ignoring line numbers; report errors not in the baseline, max 10, each with
  line and message, plus a count of pre-existing errors. Severity `error` only.
- Result shape: the tool's `data` gains `diagnostics: {checker, status: clean|new_errors|unavailable|timeout,
  new: [...], preexisting_count}`. A missing checker or timeout (15 s) is `unavailable`/`timeout` and
  never fails the edit.
- New errors don't block completion by themselves (existing test gates still do); the model sees them
  and is expected to fix them. One line in `VERNA.md` tool contracts says so.
- Runs under the turn's cancellation/deadline via the owned-process runner; not run for dry runs.

## Left to the builder

Exact turn-counter storage, prompt wording for the review, checker command flags, how the baseline cache
is scoped (turn vs conversation), and which `VERNA.md` sentences can be tightened safely.
