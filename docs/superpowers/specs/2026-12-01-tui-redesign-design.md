# Verna TUI redesign

Date: 2026-12-01
Sketch: [2026-12-01-tui-redesign-sketch.html](2026-12-01-tui-redesign-sketch.html) (open in a browser;
six screens, a key map and the palette). Where this doc and the sketch disagree, this doc wins.

## Intent

The full-screen app (`App/tui/`, Textual) was modelled on OpenCode: a big centred block-letter
wordmark, an input box with a coloured left bar, and a right sidebar of stacked facts (context,
cost, model, effort, permission, engine, skills, plan, services, changes, folder). Hiro wants
Verna's terminal app to have its own design: pretty, intuitive and efficient, and not a copy
of another tool.

The direction: one full-width column with a narrow speaker gutter, information placed where it
applies instead of in a sidebar, tool work that folds away once a turn ends, approvals answered
inline, one finder for everything searchable, and the desktop app's Grafite palette so the
terminal and the window feel like the same Verna.

## Goals

1. The transcript gets the full terminal width. The sidebar is removed.
2. Everything the sidebar showed is still reachable: what you need while working stays on
   screen; the rest is one key away (Glance, `ctrl+g`).
3. Long sessions stay readable: a finished turn's tool steps collapse to one summary line.
4. Approvals and Verna's menu questions are answered where they come up, with one key, without
   a modal covering the conversation.
5. One search for commands, files and conversations.
6. Hints show only what can be done in the current state.
7. Same colours as the desktop app (DESIGN.md tokens), dark and light.
8. Works at 80 columns as well as at 160.

## Non-goals

- No engine, host or protocol changes. The redesign is the TUI layer only; it uses the events,
  requests and replies that exist today (see Constraints).
- No new approval behaviour that needs the engine (editing a tool call's arguments before it
  runs). The sketch's `e edit first` key is dropped from v1.
- No change to slash commands' behaviour, only to how they are found and shown.
- No pinned Glance on wide terminals in v1 (the sketch mentions it as an option).
- The desktop app (`App/ui/`) and Android are out of scope.

## Anti-goals (a failure even if it works)

- **Slower.** No extra model calls (the home greeting is a fixed list, not generated: on Strata
  any extra request costs a prompt re-read). Rendering a long transcript must not get slower than
  today; folding should make it faster.
- **Information lost.** Anything the sidebar showed that has no place on screen or in Glance.
- **Relearning.** Today's keys keep working (see Keys).
- **Looking like another tool.** Not OpenCode's layout, and not a reskin of it.

## Constraints

- Textual `>=8.2,<9`, on Windows Terminal. The Shift+Enter patch (`App/tui/keys.py`) stays.
- Approval replies are exactly `'yes' | 'conversation' | 'no'` (`App/tui/bridge.py`
  `ConfirmRequest`). `[a]` already names its scope via `tools.permissions.grant_scope`.
- Menu requests reply with a choice string or `None` (`MenuRequest`), with an optional custom answer.
- Messages typed during a turn are already queued and sent in order when it ends (`VernaApp.queued`).
- Per-round cost data already arrives as `'round'` events (`App/tui/cost.py`).
- The conversation list already exists (`SessionsModal`'s source).
- Glyphs used: `◆ › » ◇ ∴ ▸ ▾ ├ │ └ ╭ ╮ ╰ ╯ ● ◐ ◓ ◑ ◒ ○ ▰ ▱ ✗ ✓`. Windows Terminal with Cascadia
  Mono renders all of them; each needs an ASCII fallback (below) for consoles that don't.
- The TUI is in English (the desktop app is in Portuguese; that stays as it is).

## Approaches

1. **Evolve the current app in place, in stages (chosen).** Keep `VernaApp`, the bridge, the
   turn runner and the command dispatch; replace the screens' layout and widgets stage by stage,
   each stage shippable and tested. Least risk: the plumbing (threads, reconnects, approvals,
   queueing) is untouched and already tested.
2. **A parallel app behind a flag** (`verna --tui2`), switched over at the end. Easy to compare
   side by side, but it duplicates ~4.7k lines of plumbing that would drift while both exist.
3. **Another framework** (Ink, ratatui, prompt_toolkit). Rejected: Textual works, the
   Windows-specific input fix and the tests are built on it, and nothing in the design needs more
   than Textual offers.

Hiro handed over the how; approach 1 is Claude's call.

## The design

### Layout (every chat screen)

```
ribbon      title                                  model · backend   ▰▰▰▰▱▱ 41%   92% cached
rule        ─────────────────────────────────────────────────────────────────────────────
transcript  (gutter 6 + 2 spaces) blocks…
plan strip  (only while a plan is active)
dock        prompt band, mode sigil at the left
hint line   mode word + state on the left, actionable keys on the right
```

- **Ribbon** (1 line, top): conversation title (bold), then right-aligned model · backend,
  a 10-cell context meter with percent, and the last round's cached share. While tokens are
  being generated, the cached share is replaced by the live rate (`38 tok/s`).
- **Gutter** (≥ 100 columns): a 6-column right-aligned speaker label, `you` in muted, `verna`
  in accent, on the first line of each message. Below 100 columns the gutter is 2 columns:
  `›` for you, `◆` for Verna.
- **Dock**: a full-width band in the dock colour, 3 lines minimum (blank, prompt, blank), grows
  with the text up to 8 lines. The mode sigil starts the prompt line: `›` chat (accent),
  `»` auto (success), `◇` plan (warning). No border.
- **Hint line** (1 line, bottom): mode word in its colour and bold, then a short state note
  (`tab to switch` when idle and empty, `sends when this turn ends` when a message is typed
  during a turn, `reads only` in plan mode). Right side: the keys that do something now:
  - idle: `@ file   ! shell   / command` (home) or `/ finder   ctrl+g glance` (chat)
  - working: `esc stop   ctrl+t thinking   ctrl+o expand`
  - waiting on an approval or menu: the card's keys, and the mode word is replaced by
    `waiting on you` in warning colour.

### Transcript blocks

- **User message**: gutter label + text, no background or border.
- **Thinking**: `∴ thought for 6s` in faint, `ctrl+t to read` after it. Expands in place
  (today's `ThinkingLine` behaviour, restyled).
- **Answer text**: Markdown as today, aligned to the text column.
- **Tool group**: a run of consecutive tool calls forms one tree:
  `├ verb   target   detail …   time` with the verb in a 7-column muted column, the time
  right-aligned. The last item uses `└`. While running, the time is a spinner (`◐◓◑◒`) and the
  running time; a command shows its last notable output line in faint.
  - Edits show `+N −M` and up to 3 diff lines inline on tinted backgrounds, then
    `… N more lines   ctrl+o`.
  - A failed step: verb in error colour with `✗`, the result's last error line shown under it
    in error colour, and the group stays expanded until the turn ends.
- **Folding**: when the turn ends, each tool group collapses in place to one line:
  `▸ 7 steps · read 3 · edited 2 · ran 2` (counts by verb), with `· 1 failed` in error colour
  when any failed. Clicking a summary toggles it (`▾` when open); `ctrl+o` toggles the newest
  group (while running: the newest step's full output, as today). Answer text and thinking
  lines are not folded.
- **Receipt line**: after each finished turn, right-aligned in faint:
  `24s · 3 rounds · 18.2k tokens · 88% cached` (turn time, model rounds, prompt+generated
  tokens, last round's cached share). Replaces the sidebar's Cost section. `/cost` is unchanged.
- **Status notes** (queued, interrupted, failed, incomplete): one faint line in the text
  column, error colour for failures. Same texts as today.
- **Command output** (`/status` etc.): as today, with a faint `│` rail instead of a border.

### Inline cards (approvals, menus, plan results)

A card is a bordered block in the transcript (rounded, warning colour), at the point where the
request arrived. The prompt keeps focus for typing; the card's keys work while the prompt is
empty. When answered, the card collapses to one faint line (`✓ allowed once: run git commit …`,
`✗ denied`, `→ chose: Option B`), so the transcript records the decision.

- **Approval**: title `needs you`, the preview (`approvals._preview`: command, code, text or
  diff, max 18 lines, scrollable as today), then keys:
  `y once   a always for <grant_scope>   n no`. Esc = no, as today.
  After `n`, the prompt's placeholder becomes `say why (optional)…`; what Hiro types is queued
  like any message typed during a turn.
- **Menu** (Verna asks a question): title is the question; options numbered `1`–`9`, ↑↓ +
  enter also work; the last row is `type your own answer…`, which focuses the prompt and sends
  the typed text as the custom answer. Esc cancels (`None`).
- **Expired request** (`RequestExpired`): the card collapses to `expired` in faint.
- **Plan result**: plan mode today only sends the `read_only` permission
  (`App/cli/session.py`); Verna's plan is ordinary answer text and may or may not include
  `update_plan` steps. So every finished plan-mode turn ends with a card titled `proposed plan`:
  it lists the steps when the turn produced `update_plan` steps, and otherwise holds only the keys
  `y go, in auto   n keep planning`. `y` switches the mode to auto and sends
  `Go ahead with the plan.` as the next message; `n` collapses the card and focuses the prompt.

Only one card takes keys at a time (the newest unanswered one). Card keys act while the prompt
is empty. When the prompt has text (a queued message being written), the card's key hint reads
`tab to answer`: `tab` moves focus to the card, its keys work, and focus returns to the prompt
with the text intact once it is answered.

### Plan strip

While a turn has plan steps and the turn runs, one line above the dock in the sheet colour:
`plan  ● done step   ◐ current step   ○ pending step   2/4`. Done steps muted, current in
text colour, pending faint. When it doesn't fit, done steps go first, replaced by `3 done`.
Hidden when the turn ends (the transcript's plan block remains, restyled as a compact list).

### Glance (`ctrl+g`; `ctrl+b` and `/side` are aliases, `/glance` is new)

A bottom sheet over the lower part of the transcript; the transcript above stays visible
(dimmed) and the prompt keeps working. Four columns (stacked two by two below 100 columns):

| Context | Changes | Running | Session |
|---|---|---|---|
| meter + %, used / max, last round cached, cache-miss reason | changed files with `+/−`, `d` diff, `u` undo | background services (today's `Services`), with last error line | model · backend, effort, permission, mode, active skills, engine, folder:branch, version |

It is filled from `VernaApp.side_info()` (fields regrouped, none dropped). `d` and `u` open
the existing Changes and Undo views. Esc closes it.

### The finder (`/` on an empty prompt, `ctrl+p`)

One bottom sheet replacing four searches: slash autofill (`CommandHints`), the ctrl+p palette
(`VernaCommands`), the `@` file finder (`FileFinderModal`) and the conversation picker
(`SessionsModal`).

- Results are grouped: **commands** (name, description, current value when it has one, its
  shortcut), **files** (name with matched part bold, folder, `changed today` when Verna touched it),
  **conversations** (title, last activity).
- The query is what follows the trigger in the prompt; the prompt line is the search box.
  `/` searches everything with commands first; `@` limits to files; `#` limits to conversations.
  `ctrl+l` opens it pre-filled with `#`.
- ↑↓ choose, tab completes into the prompt, enter runs (command), attaches (file) or opens
  (conversation). Esc closes and leaves the typed text.
- Once the typed text is a complete command plus arguments (`/model qfn`), the sheet closes and
  enter runs it through `commands.dispatch`, as autofill does today.
- Header line: the query on the left, keys on the right.

### Other pickers and dialogs

Model, effort, skills, theme, changes, undo, help and the `ListModal` family become bottom
sheets with the same header line (title left, keys right) instead of centred cards. Their
contents and behaviour don't change.

### Home screen

- Top line: `◆ verna` at the left, model · backend at the right.
- A greeting line in italics, picked at random from a fixed list in the code (about 20 lines in
  Verna's voice: dry, playful, short). No model call.
- The dock and hint line as on the chat screen, placeholder `What are we doing?`.
- `pick up where you left off`: the 3 most recent conversations in this folder, keys `1`–`3`
  (active only while the prompt is empty), title, `when · N messages` (the count the
  conversation list already returns; the sketch's "turns" is wrong); then
  `all conversations  ctrl+l`. Hidden when the folder has none.
- The night-shift line (today's `#night-shift`) goes under the list, once, as today.
- The rotating tips go away (the hint line and the finder cover them).
- Bottom line: folder, branch with `✓` when clean, and `1–3 resume   f1 keys` on the right.
- The `logo.py` block wordmark is removed.

### Colour

Themes keep their names (`verna-dark`, `verna-light`, `verna-contrast`) so saved choices still
apply. Dark and light take DESIGN.md's Grafite and Papel tokens:

| Role | Dark (Grafite) | Light (Papel) |
|---|---|---|
| background | `#181b20` | `#faf9f6` |
| dock | `#1e2229` | `#f1f0ed` |
| sheet | `#20252e` | `#ffffff` |
| highlight row | `#282e38` | `#e7e7e5` |
| text | `#e9e7e2` | `#292d37` |
| muted | `#aaaeb9` | `#5e6370` |
| faint | `#8a90a3` | `#666b78` |
| accent, chat | `#acbafa` | `#4e5ea3` |
| success, auto | `#8fc9ae` | `#3d7a5a` |
| warning, plan, cards | `#dcc28b` | `#8a6512` |
| error | `#ed9d9d` | `#ad3549` |
| diff added / removed | `#a8dec0` / `#f3b8b8` on 8% tints | `#2f7a52` / `#ad3549` on 8% tints |

Faint text must still meet 4.5:1 on its background. High contrast keeps today's values, with
mode colours remapped the same way (chat = primary, auto = success, plan = warning).

### Keys

All of today's keys keep working. New: `ctrl+g` Glance, `1`–`3` on home (empty prompt),
card keys (`y a n`, `1`–`9`) while a card waits and the prompt is empty, `#` as a finder trigger.
`ctrl+b` becomes an alias of `ctrl+g`. F1's list (`modals.KEYS`) is updated to match.

### ASCII fallback

A `--ascii` option (and auto-detection when the console can't render box drawing) swaps:
`◆→*  ›→>  »→>>  ◇→?  ∴→~  ▸→+  ▾→-  ├│└→|  ╭╮╰╯─→+ + + + -  ●→*  ◐◓◑◒→|/-\  ○→.  ▰→#  ▱→.  ✗→x  ✓→v`.

## What's left to the builder

- Widget structure and file layout (new widgets for the ribbon, gutter, tool group, card, sheet
  and finder; which of `side.py`, `logo.py`, `palette.py`, `CommandHints` are deleted or folded in).
- The exact greeting lines.
- Stage order. Suggested: colours and themes → transcript (gutter, tool groups, folding,
  receipt) → inline cards → ribbon, hint line and Glance (sidebar removed) → finder and sheets →
  home → narrow layout and ASCII fallback.
- Updating `tests/test_tui_*.py` for the new widgets, plus tests for folding, card replies
  (each maps to the right `reply` value), Glance showing every `side_info` field, the finder's
  grouping and triggers, and the 80-column layout.

## Calls made without Hiro (check these)

1. Approach 1 (evolve in place, in stages).
2. `e edit first` dropped from approvals in v1 (needs engine support).
3. `n` on an approval asks for an optional reason through the prompt, queued as a normal message.
4. Every plan-mode turn ends with a plan card; `y` switches to auto and sends
   `Go ahead with the plan.`
5. Menus become inline cards like approvals.
6. All pickers and dialogs become bottom sheets.
7. Home greeting from a fixed list (no model call); rotating tips removed.
8. Light theme colours for success, warning, faint and diffs (not in DESIGN.md) chosen here.
9. Ribbon shows tok/s while generating instead of the cached share.
10. TUI stays in English.
