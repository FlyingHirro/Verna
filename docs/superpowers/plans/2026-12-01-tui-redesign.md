# Verna TUI Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the OpenCode-style full-screen app with the one-column design: speaker gutter, folding tool trees, inline cards, ribbon and hint line, Glance, one finder, a new home screen and the Grafite palette.

**Architecture:** Evolve `App/tui/` in place, stage by stage. `VernaApp`, `TurnRunner`, the bridge messages, command dispatch, queueing and reconnects stay as they are; screens, widgets and CSS change. Each task leaves the app runnable with its tests green.

**Tech Stack:** Python 3.14, Textual `>=8.2,<9`, Rich, `unittest` + Textual Pilot (`IsolatedAsyncioTestCase`, `app.run_test`).

**Spec:** `docs/superpowers/specs/2026-12-01-tui-redesign-design.md` (sketch: `docs/superpowers/specs/2026-12-01-tui-redesign-sketch.html`). Read both before Task 1. Where they disagree, the spec wins.

## Global Constraints

- No engine, host or protocol changes. Only `App/tui/`, `App/cli/args.py` (the `--ascii` flag), `tests/test_tui_*.py`, README's TUI section.
- Approval replies stay exactly `'yes' | 'conversation' | 'no'`; menu replies a choice string or `None`.
- No model calls added anywhere (home greeting is a fixed list).
- All of today's keys keep working: Enter, Shift+Enter/Ctrl+J/Alt+Enter, Esc, Ctrl+C, Ctrl+D, Tab, Ctrl+P, Ctrl+B, Ctrl+T, Ctrl+O, Ctrl+L, Ctrl+K, PageUp/PageDown, Ctrl+Home/Ctrl+End, F1.
- Theme names stay `verna-dark`, `verna-light`, `verna-contrast`.
- Faint text ≥ 4.5:1 contrast on background, dock and sheet in dark and light.
- Narrow layout below `NARROW_WIDTH = 100` columns.
- TUI copy is English. Exact strings from the spec are used verbatim (listed in each task).
- Every glyph goes through `App/tui/glyphs.py` (`g(name)`), never a literal in widget code.
- Run tests with: `.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_tui_*.py"` (full suite before the last commit: `-p "test_*.py"`).
- Work on branch `tui-redesign` off `main`.

## Review Focus

1. **Approval arrives while Hiro is typing a queued message:** `y`/`a`/`n` must go into the prompt, not answer the card; `tab` then the key answers it, and the typed text survives. (Task 8: `test_card_keys_do_not_eat_typed_text`)
2. **Turn cancelled or request expired with a card open:** the card collapses (`✗ denied` / `expired`), the default reply is sent exactly once, focus returns to the prompt. (Task 8: `test_cancel_with_open_card_replies_default_once`)
3. **Theme switch while cards, tool groups and the ribbon are on screen:** everything recolours, nothing crashes, text unchanged. (Task 8: `test_theme_switch_with_card_and_group`)
4. **Terminal resized across 100 columns mid-turn:** gutters switch label ↔ glyph, ribbon trims, nothing is lost or duplicated. (Task 3: `test_resize_switches_gutter`; Task 6: `test_ribbon_narrow_drops_model`)
5. **Finder opened in a huge folder while the file scan still runs:** commands and conversations show at once; files show `scanning…` and fill in later; typing never blocks. (Task 11: `test_finder_while_scanning`)

---

### Task 1: Glyph table and ASCII fallback

**Files:**
- Create: `App/tui/glyphs.py`
- Modify: `App/cli/args.py` (`Options`, `build_parser`), `App/tui/__init__.py` (`run_tui`)
- Test: `tests/test_tui_glyphs.py`

**Interfaces:**
- Produces: `g(name: str) -> str`; `use_ascii(on: bool) -> None`; `ascii_wanted(env: Mapping[str, str], platform: str) -> bool`; `Options.ascii: bool = False`.

Glyph names and values (Unicode → ASCII), exactly:
`mark ◆ *`, `you › >`, `chat › >`, `auto » >>`, `plan ◇ ?`, `thought ∴ ~`, `closed ▸ +`, `open ▾ -`, `branch ├ |`, `pipe │ |`, `last └ |`, `done ● *`, `pending ○ .`, `meter_on ▰ #`, `meter_off ▱ .`, `fail ✗ x`, `ok ✓ v`, `tl ╭ +`, `tr ╮ +`, `bl ╰ +`, `br ╯ +`, `h ─ -`, `v │ |`, `spinner ◐◓◑◒ |/-\`.

- [ ] **Step 1: Write the failing tests**

```python
class GlyphTests(unittest.TestCase):
    def tearDown(self):
        glyphs.use_ascii(False)

    def test_unicode_by_default(self):
        self.assertEqual(glyphs.g('mark'), '◆')
        self.assertEqual(glyphs.g('spinner'), '◐◓◑◒')

    def test_ascii_swaps_every_name(self):
        glyphs.use_ascii(True)
        self.assertEqual(glyphs.g('auto'), '>>')
        self.assertEqual(glyphs.g('spinner'), '|/-\\')
        self.assertEqual(set(glyphs.UNICODE), set(glyphs.ASCII))
        self.assertTrue(all(ch.isascii() for v in glyphs.ASCII.values() for ch in v))

    def test_ascii_wanted(self):
        self.assertTrue(glyphs.ascii_wanted({'VERNA_ASCII': '1'}, 'linux'))
        self.assertFalse(glyphs.ascii_wanted({'WT_SESSION': 'x'}, 'win32'))
        self.assertFalse(glyphs.ascii_wanted({'TERM_PROGRAM': 'vscode'}, 'win32'))
        self.assertTrue(glyphs.ascii_wanted({}, 'win32'))
        self.assertFalse(glyphs.ascii_wanted({}, 'linux'))

    def test_ascii_flag_parses(self):
        from App.cli.args import parse
        self.assertTrue(parse(['--ascii']).ascii)
        self.assertFalse(parse([]).ascii)
```

- [ ] **Step 2: Run, expect FAIL** (`ModuleNotFoundError: App.tui.glyphs`): `.\.venv\Scripts\python.exe -m unittest tests.test_tui_glyphs -v`
- [ ] **Step 3: Implement** `glyphs.py` (module-level `UNICODE`, `ASCII` dicts, a private current table), add `--ascii` (`action="store_true"`, help `"draw with ASCII only"`) and `Options.ascii`, and in `run_tui` call `glyphs.use_ascii(options.ascii or glyphs.ascii_wanted(os.environ, sys.platform))` before building the app.
- [ ] **Step 4: Run, expect PASS.**
- [ ] **Step 5: Commit** `git add App/tui/glyphs.py App/cli/args.py App/tui/__init__.py tests/test_tui_glyphs.py && git commit -m "TUI: glyph table with an ASCII fallback"`

---

### Task 2: Grafite and Papel themes

**Files:**
- Modify: `App/tui/app.py` (`VERNA_DARK`, `VERNA_LIGHT`, `VERNA_CONTRAST`), `App/tui/widgets.py` (`PALETTE`, `_THEME_FALLBACKS`), `App/tui/theme.tcss` (colour references only)
- Test: `tests/test_tui_theme.py`

**Interfaces:**
- Produces theme variables every later task reads through `palette(app)`: `verna-text`, `verna-muted`, `verna-faint`, `verna-dock`, `verna-sheet`, `verna-highlight`, `mode-chat`, `mode-auto`, `mode-plan`, `diff-add`, `diff-del`. `verna-ver`/`verna-na` are removed in Task 13 (logo); keep them until then.

Values (spec, Colour table): dark `background #181b20`, `surface/verna-dock #1e2229`, `verna-sheet #20252e`, `verna-highlight #282e38`, `foreground/verna-text #e9e7e2`, `verna-muted #aaaeb9`, `verna-faint #8a90a3`, `primary/accent/mode-chat #acbafa`, `success/mode-auto #8fc9ae`, `warning/mode-plan #dcc28b`, `error #ed9d9d`, `diff-add #a8dec0`, `diff-del #f3b8b8`. Light: `#faf9f6`, `#f1f0ed`, `#ffffff`, `#e7e7e5`, `#292d37`, `#5e6370`, `#666b78`, `#4e5ea3`, `#3d7a5a`, `#8a6512`, `#ad3549`, `#2f7a52`, `#ad3549`. Contrast: keep values, set `mode-chat` = primary, `mode-auto` = success, `mode-plan` = warning, `verna-faint #bcbcbc`, `verna-dock #0c0c0c`, `verna-sheet #1c1c1c`, `verna-highlight #303030`.

- [ ] **Step 1: Write the failing tests**

```python
def contrast(a: str, b: str) -> float:  # WCAG relative-luminance ratio
    ...

class ThemeTests(unittest.TestCase):
    def test_dark_tokens(self):
        from App.tui.app import VERNA_DARK
        self.assertEqual(VERNA_DARK.background, '#181b20')
        self.assertEqual(VERNA_DARK.variables['verna-faint'], '#8a90a3')
        self.assertEqual(VERNA_DARK.variables['mode-plan'], VERNA_DARK.warning)

    def test_faint_meets_aa_everywhere(self):
        from App.tui.app import VERNA_DARK, VERNA_LIGHT
        for theme in (VERNA_DARK, VERNA_LIGHT):
            v = theme.variables
            for bg in (theme.background, v['verna-dock'], v['verna-sheet']):
                self.assertGreaterEqual(contrast(v['verna-faint'], bg), 4.5, (theme.name, bg))
            self.assertGreaterEqual(contrast(v['verna-muted'], v['verna-highlight']), 4.5, theme.name)

    def test_mode_colours_follow_semantics(self):
        from App.tui.app import THEMES
        for theme in THEMES.values():
            self.assertEqual(theme.variables['mode-auto'], theme.success)
            self.assertEqual(theme.variables['mode-plan'], theme.warning)
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** the three themes and `widgets.PALETTE` fallbacks (dark values) with the variables above; in `theme.tcss` replace `$panel-lighten-2` borders with `$verna-faint` and surfaces with `$verna-dock` / `$verna-sheet` where the element is a dock or sheet.
- [ ] **Step 4: Run** the new test plus `tests.test_tui_home` and `tests.test_tui_chat`, expect PASS (fix any test that asserted old hex values).
- [ ] **Step 5: Commit** `"TUI: Grafite and Papel themes from DESIGN.md"`

---

### Task 3: Turns and the speaker gutter

**Files:**
- Modify: `App/tui/widgets.py` (`Turn`, `UserMessage`, `Transcript`), `App/tui/chat.py` (`on_resize`), `App/tui/theme.tcss`
- Test: `tests/test_tui_chat.py`

**Interfaces:**
- Consumes: `g('you')`, `g('mark')` (Task 1).
- Produces: `NARROW_WIDTH = 100` (widgets.py); `class Turn(Vertical)` with `__init__(self, speaker: Literal['you', 'verna'])`, `body: Vertical` property, `set_narrow(narrow: bool) -> None`, `gutter_text: str` property; `Transcript.current_turn(speaker: str) -> Turn`; `Transcript.set_narrow(narrow: bool) -> None`; `Transcript.verna_body() -> Vertical` (body of the current Verna turn, created on demand).

Behaviour: a Turn is `Horizontal(Static.gutter, Vertical.turn-body)`. Wide gutter: 6 columns, label right-aligned (`you` in `verna-muted`, `verna` in `primary`), then 2 columns of margin. Narrow: 2 columns, `g('you')` / `g('mark')`. The label is on the first row only. `add_user` always starts a new `you` turn; every Verna block (`AnswerBlock`, `ThinkingLine`, tool groups, plan, status notes during a turn) mounts in `verna_body()`. `command_output` and `shell_output` mount at transcript level with an 8-column left margin (CSS class `.unturned`). `UserMessage` drops its background and border.

- [ ] **Step 1: Write the failing tests** (in `ChatScreenTests`)

```python
async def test_messages_sit_in_turns_with_gutter(self):
    from App.tui.widgets import Turn, UserMessage, AnswerBlock
    app = self.app(ScriptSession([delta('Hi')]))
    async with app.run_test(size=(120, 30)) as pilot:
        await pilot.pause(); await self.send(app, pilot, 'hello')
        turns = list(self.transcript(app).query(Turn))
        self.assertEqual([t.speaker for t in turns], ['you', 'verna'])
        self.assertEqual(turns[0].gutter_text.strip(), 'you')
        self.assertEqual(turns[1].gutter_text.strip(), 'verna')
        self.assertIsNotNone(turns[0].body.query_one(UserMessage))
        self.assertIsNotNone(turns[1].body.query_one(AnswerBlock))

async def test_resize_switches_gutter(self):
    from App.tui.widgets import Turn
    app = self.app(ScriptSession([delta('Hi')]))
    async with app.run_test(size=(120, 30)) as pilot:
        await pilot.pause(); await self.send(app, pilot, 'hello')
        await pilot.resize_terminal(80, 30); await pilot.pause()
        self.assertEqual([t.gutter_text.strip() for t in self.transcript(app).query(Turn)], ['›', '◆'])
        await pilot.resize_terminal(120, 30); await pilot.pause()
        self.assertEqual([t.gutter_text.strip() for t in self.transcript(app).query(Turn)], ['you', 'verna'])
        self.assertEqual(len(list(self.transcript(app).query(Turn))), 2)
```

(If `pilot.resize_terminal` is unavailable in Textual 8.2, use `app.run_test(size=...)` twice and drive `ChatScreen.on_resize`; keep the assertions.)

- [ ] **Step 2: Run, expect FAIL** (`ImportError: Turn`).
- [ ] **Step 3: Implement** `Turn`, `current_turn`, `verna_body`, route `_add` through `verna_body()`, and `ChatScreen.on_resize` → `self.set_class(width < NARROW_WIDTH, '-narrow')` + `transcript.set_narrow(...)`.
- [ ] **Step 4: Run `tests.test_tui_chat`, expect PASS** (existing queries like `transcript.query(UserMessage)` are recursive and keep working).
- [ ] **Step 5: Commit** `"TUI: speaker turns with a gutter instead of bordered messages"`

---

### Task 4: Tool groups, inline previews and folding

**Files:**
- Create: `App/tui/work.py`
- Modify: `App/tui/widgets.py` (`ToolLine`, `ToolBlock`, `Transcript.tool_start/tool_result/expand_last_tool/end_turn/answer_delta`), `App/tui/chat.py` (`action_expand_tool`)
- Test: `tests/test_tui_chat.py`, `tests/test_tui_work.py`

**Interfaces:**
- Consumes: `Transcript.verna_body()` (Task 3), `g(...)` (Task 1).
- Produces:
  - `tool_verb(name: str) -> str` with `VERBS = {'read_file': 'read', 'grep': 'search', 'glob': 'search', 'web_search': 'search', 'edit_file': 'edit', 'write_file': 'edit', 'file_ops': 'edit', 'run_command': 'run', 'execute_code': 'run', 'process_session': 'run'}`; any other name → first word of `tool_title(name)`, lower-cased.
  - `PAST = {'read': 'read', 'search': 'searched', 'edit': 'edited', 'run': 'ran'}`.
  - `summary_text(steps: list[tuple[str, str]]) -> tuple[str, int]`: steps are `(verb, state)` with state `'ok' | 'error' | 'running'`; returns (`'7 steps · read 3 · edited 2 · ran 2'`, failed count). Verbs in first-appearance order; verbs not in `PAST` are summed into `'N other'` at the end; `'1 step'` singular.
  - `diff_counts(diff: str) -> tuple[int, int]`: added/removed lines, ignoring `+++`/`---` headers.
  - `class ToolGroup(Vertical)`: `lines: list[ToolLine]`, `folded: bool`, `fold() -> None`, `toggle() -> None`, `summary_plain: str`, `failed: int`.
  - `ToolLine.plain` (overrides `Block.plain`): running `'{b} {verb} {summary}'`; ok `'{b} {verb} {summary} {d:.1f}s'`; error `'{b} {verb} ✗ {summary}'` + `'\n{reason}'`; `{b}` is `g('branch')` or `g('last')` for the group's last line. Edits append `' +A −R'` after the summary when a diff is known.
  - `Transcript.toggle_newest() -> bool`.

Behaviour (spec, Transcript blocks → Tool group / Folding): consecutive tools share a group; answer text or thinking closes the group (next tool starts a new one). Verb column 7 wide, time right-aligned (Rich `Table.grid`, left ratio 1, right no-wrap). Running lines show `g('spinner')` frame + elapsed seconds; the group owns one 0.25 s interval while any line runs. Diff preview: first 3 `+`/`-` lines (tinted `diff-add`/`diff-del` at 8%), then `… N more lines   ctrl+o`. Command output is hidden by default (expand with ctrl+o/click); a failed step shows its reason line in `error`. `end_turn` folds every group of the turn: one line `g('closed') + ' ' + summary` (+ `' · N failed'` in `error`); click toggles (`g('open')` when open). `ctrl+o`: while a group is live, expand the newest line's output (today's behaviour); otherwise toggle the newest group.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_tui_work.py
class WorkTests(unittest.TestCase):
    def test_summary(self):
        steps = [('read', 'ok')] * 3 + [('edit', 'ok')] * 2 + [('run', 'error'), ('run', 'ok')]
        self.assertEqual(work.summary_text(steps), ('7 steps · read 3 · edited 2 · ran 2', 1))
        self.assertEqual(work.summary_text([('fetch', 'ok')]), ('1 step · 1 other', 0))

    def test_verbs(self):
        self.assertEqual(work.tool_verb('run_command'), 'run')
        self.assertEqual(work.tool_verb('mcp spotify_play'), 'spotify')

    def test_diff_counts(self):
        self.assertEqual(work.diff_counts('--- a/x\n+++ b/x\n@@ -1 +1 @@\n-old\n+new\n+more\n'), (2, 1))
```

```python
# tests/test_tui_chat.py — replace test_tool_lines_and_failure_mark and test_diff_result_renders_bordered_block
async def test_tools_form_a_tree_then_fold(self):
    from App.tui.work import ToolGroup
    ... # same ScriptSession script as today's test_tool_lines_and_failure_mark
    group = self.transcript(app).query_one(ToolGroup)
    self.assertTrue(group.folded)
    self.assertEqual(group.summary_plain, '2 steps · read 1 · ran 1 · 1 failed')
    group.toggle(); await pilot.pause()
    self.assertEqual([l.plain.split('\n')[0][:9] for l in group.lines], ['├ read sr', '└ run ✗ p'])
    self.assertIn('exit code 1: 3 failed', group.lines[1].plain)

async def test_text_between_tools_starts_new_group(self):
    # tool, delta('x'), tool → two ToolGroups

async def test_diff_preview_shows_three_lines(self):
    # an edit_file result with 6 changed lines: block.plain has 3 change lines and '… 3 more lines   ctrl+o'
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** `work.py`, restyle `ToolLine`/`ToolBlock`, group management in `Transcript` (`self._group`), `toggle_newest`, and point `ChatScreen.action_expand_tool` at it.
- [ ] **Step 4: Run `tests.test_tui_work tests.test_tui_chat`, expect PASS.**
- [ ] **Step 5: Commit** `"TUI: tool steps as a tree that folds when the turn ends"`

---

### Task 5: Thinking line, receipt line, quieter notes

**Files:**
- Modify: `App/tui/widgets.py` (`ThinkingLine`, `StatusNote`, `CommandOutput`, new `Receipt`), `App/tui/cost.py`, `App/tui/chat.py` (`begin_turn`, `turn_finished`), `App/tui/theme.tcss`
- Test: `tests/test_tui_chat.py`, `tests/test_tui_cost.py` (create if absent; else add to the file that tests `cost`)

**Interfaces:**
- Produces: `cost.duration(seconds: float) -> str` (`'24s'`, `'1m 05s'`; moved from `side._duration`); `cost.receipt_text(rounds: list[dict], seconds: float) -> str`; `class Receipt(Block)` with `__init__(text: str)`.

`receipt_text`: parts joined by `' · '`: `duration(seconds)`, `'1 round'`/`'N rounds'`, `short(sum of prompt_tokens + generated_tokens) + ' tokens'` (omitted when no round has counts), `f'{cached_share(last)}% cached'` (omitted when unknown). Example: `'24s · 3 rounds · 18.2k tokens · 88% cached'`.

ThinkingLine: live `'{spinner} thinking…'`; done `'∴ thought for 6s'` + `'  ctrl+t to read'` (both `verna-faint`); expanded adds the reasoning in `verna-muted` below. Receipt is right-aligned, `verna-faint`, mounted in the Verna turn after the answer when status is `completed` or `incomplete`, using the rounds of the finished turn (`app.cost_rounds` where `turn == app.cost_turn`) and `monotonic() - turn start`. CommandOutput: `│` rail in `verna-faint` instead of a border.

- [ ] **Step 1: Failing tests**: `receipt_text([{'prompt_tokens': 9000, 'generated_tokens': 200, 'cached_tokens': 7920}]*2, 24.2) == '24s · 2 rounds · 18.4k tokens · 88% cached'`; `receipt_text([], 3) == '3s · 0 rounds'`; chat test: after a turn whose script includes a `round` text event, `transcript.query_one(Receipt).plain` starts with the duration and contains `'1 round'`; update `test_thinking_collapses_to_thought_for` to expect `'∴ thought for '`.
- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS.**
- [ ] **Step 5: Commit** `"TUI: receipt line per turn, quieter thinking line"`

---

### Task 6: Ribbon, dock and hint line (status bar and mode line go)

**Files:**
- Create: `App/tui/bars.py`
- Modify: `App/tui/chat.py` (compose, turn lifecycle, `task_event`, `action_interrupt`), `App/tui/screens.py` (`mode_line`, `show_mode` removed; home uses `HintLine` and the dock), `App/tui/app.py` (`refresh_side` → `refresh_info`, also updates the ribbon), `App/tui/widgets.py` (delete `StatusBar`), `App/tui/theme.tcss`
- Test: `tests/test_tui_bars.py`, `tests/test_tui_chat.py`, `tests/test_tui_home.py`

**Interfaces:**
- Produces:
  - `meter(used, maximum, cells: int = 10) -> tuple[int, int | None]` → (filled cells clamped 0..cells, rounded percent or None).
  - `class Ribbon(Widget)`: `set_title(str)`, `set_model(model: str, backend: str)`, `set_context(used=None, maximum=None, rate=None)`, `set_cached(pct: int | None)`, `set_generating(bool)`, `set_narrow(bool)`, `plain: str`.
  - `hint_parts(mode: str, state: str, screen: Literal['home', 'chat'], keys: Sequence[tuple[str, str]] = ()) -> tuple[str, str, str]` → (mode word, state note, right-hand keys text). States: `'idle'`, `'queued'` (text typed during a turn), `'working'`, `'interrupting'`, `'waiting'` (card), `'behind'` (task queued behind another request).
  - `class HintLine(Widget)`: `show(mode: str, state: str, keys=()) -> None`, `plain`.
  - `VernaApp.refresh_info() -> None` (replaces `refresh_side`; keeps calling the side panel until Task 10).

Exact copy (`hint_parts`): mode words `chat`/`auto`/`plan`; `'waiting'` replaces the mode word with `waiting on you` (warning). Notes: idle+empty `tab to switch`, `'queued'` `sends when this turn ends`, plan mode always `reads only`, `'behind'` `queued behind another request`, `'interrupting'` `interrupting…`. Right: home idle `@ file   ! shell   / command`; chat idle `/ finder   ctrl+g glance`; working `esc stop   ctrl+t thinking   ctrl+o expand`; interrupting `esc give up`; waiting: the card's keys joined by three spaces. Ribbon right (wide): `'{model} · {backend}   {meter} {pct}%   {cached}% cached'`, generating: `'{rate:g} tok/s'` instead of the cached part; narrow: `'{meter} {pct}%'` only. The rule under the ribbon is a row of `g('h')` in `verna-faint`. `ChatScreen` calls `ribbon.set_generating(True)` on the first answer delta of a turn and `False` in `turn_finished`; the title comes from `app.conversation_title` (`'New conversation'` when empty). Dock: `#dock` Vertical, background `$verna-dock`, padding 1 2, prompt line starts with `g(mode)` in the mode colour. `ctrl+p` hint text is gone from the bottom (Task 11 brings `/ finder`).

- [ ] **Step 1: Failing tests**

```python
class BarsTests(unittest.TestCase):
    def test_meter(self):
        self.assertEqual(bars.meter(13400, 32768), (4, 41))
        self.assertEqual(bars.meter(None, 32768), (0, None))
        self.assertEqual(bars.meter(99999, 1000), (10, 100))

    def test_hint_parts(self):
        self.assertEqual(bars.hint_parts('chat', 'idle', 'home'), ('chat', 'tab to switch', '@ file   ! shell   / command'))
        self.assertEqual(bars.hint_parts('auto', 'working', 'chat')[2], 'esc stop   ctrl+t thinking   ctrl+o expand')
        self.assertEqual(bars.hint_parts('plan', 'idle', 'chat')[1], 'reads only')
        self.assertEqual(bars.hint_parts('chat', 'waiting', 'chat', [('y', 'once'), ('n', 'no')]),
                         ('waiting on you', '', 'y once   n no'))
```

Chat: `test_ribbon_shows_context_and_cache` (a `context` event used=13400/max=32768 then `round` → `ribbon.plain` contains `'41%'` and `'% cached'`); `test_ribbon_narrow_drops_model` (at 80 columns `model` text absent, `'41%'` present); busy turn → `app.screen.query_one(HintLine).plain` contains `'esc stop'`. Replace every `#statusbar` / `#mode-line` query in existing tests with `#ribbon` / `#hints`.

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** `bars.py`, rewire `ChatScreen` (`StatusBar` calls → `Ribbon`/`HintLine`), `HomeScreen` dock + hint line, delete `StatusBar`, `mode_line`, `show_mode`.
- [ ] **Step 4: Run `tests.test_tui_bars tests.test_tui_chat tests.test_tui_home`, expect PASS.**
- [ ] **Step 5: Commit** `"TUI: ribbon and context-aware hint line replace the status bar"`

---

### Task 7: Plan strip and compact plan block

**Files:**
- Modify: `App/tui/bars.py` (`strip_text`, `PlanStrip`), `App/tui/widgets.py` (`PlanChecklist`), `App/tui/chat.py`
- Test: `tests/test_tui_bars.py`, `tests/test_tui_chat.py`

**Interfaces:**
- Consumes: `PlanChecklist.steps: list[tuple[str, str | None]]` (exists).
- Produces: `strip_text(steps, width: int) -> str` (plain; the widget colours it); `class PlanStrip(Widget)` with `show(steps) -> None`, `hide() -> None`.

`strip_text`: `'plan  ● Find   ● Wait   ◐ Run tests   ○ Update docs'` + right-aligned `'2/4'`, fitting `width`. When too long, replace the done steps with `'N done'`; if still too long, cut the last step's text with `…`. Glyphs via `g('done')`, spinner frame 0 (`◐`) for in-progress, `g('pending')`. The strip sits between transcript and dock in `verna-sheet`, shown while busy and steps exist, hidden in `turn_finished`. `PlanChecklist` renders `● step` (muted) / `◐ step` (text, bold) / `○ step` (faint) with a `│` rail in `verna-faint`.

- [ ] **Step 1: Failing tests**: `strip_text([('A','completed'),('B','in_progress'),('C',None)], 60)` starts with `'plan  ● A   ◐ B   ○ C'` and ends with `'1/3'`; at width 30 with long names contains `'1 done'`; chat test: during a blocking turn with a plan event `#plan-strip` is displayed, after the turn it is not; update `test_plan_renders_checklist` for the new marks.
- [ ] **Step 2–4: Run FAIL → implement → PASS.**
- [ ] **Step 5: Commit** `"TUI: plan strip above the prompt while a plan runs"`

---

### Task 8: Inline approval and menu cards

**Files:**
- Create: `App/tui/cards.py`
- Modify: `App/tui/app.py` (`on_confirm_request`, `on_menu_request`, `show_request`, `close_request`, `on_request_expired`, `on_turn_finished`, `action_ctrl_c`, new `active_card`, `empty_prompt_key`, `await_custom_answer`), `App/tui/widgets.py` (`PromptInput` key handling), `App/tui/chat.py` (`action_interrupt`), `App/tui/modals.py` (remove `RequestModal`, `ConfirmModal`, `MenuModal`; keep `HelpModal`, `hint_text`, `KEYS`), `App/tui/theme.tcss`
- Test: `tests/test_tui_modals.py` (approval and menu tests rewritten), `tests/test_tui_chat.py`

**Interfaces:**
- Consumes: `Transcript.verna_body()` (Task 3), `HintLine.show` (Task 6), `approvals.confirm_header`, `approvals._preview`, `tools.permissions.grant_scope`.
- Produces:
  - `class Card(Widget)` (`can_focus = True`): `default`, `answered` (None until answered), `request_id`, `handle_key(key: str) -> bool`, `answer(value) -> None` (idempotent: the callback runs once), `answer_default() -> None`, `expire() -> None`, `hint_keys() -> list[tuple[str, str]]`, `plain: str`. Constructed with `on_answer: Callable[[object], None]`.
  - `class ApprovalCard(Card)`: `__init__(data: dict, on_answer)`; keys `y→'yes'`, `a→'conversation'`, `n→'no'`, `escape→'no'`; `hint_keys()` → `[('y', 'once'), ('a', f'always for {scope}' or 'always this conversation'), ('n', 'no')]`.
  - `class MenuCard(Card)`: `__init__(data: dict, on_answer)`; digits `1`–`9` choose; `up`/`down`/`enter`; last row `type your own answer…` when `allow_custom`; `escape → None`.
  - `preview`, `preview_kind`, `confirm_hints` move here from `modals.py` unchanged.
  - `VernaApp.active_card() -> Card | None` (newest unanswered); `VernaApp.empty_prompt_key(key: str) -> bool`; `VernaApp.await_custom_answer(card: MenuCard) -> None`.

Behaviour (spec, Inline cards): card = rounded border in `warning`, title `needs you` (approval) or the question (menu), body = `confirm_header` line + preview (max 18 lines, scrollable). Answered → one faint line: `'✓ allowed once: {header}'`, `'✓ allowed for this conversation: {scope or header}'`, `'✗ denied: {header}'`, `'→ chose: {value}'`, `'→ cancelled'`, `'expired'`. Key routing: `PromptInput` asks `app.empty_prompt_key(key)` when its text is empty and stops the event when it returns True. With text in the prompt, the hint line shows `[('tab', 'to answer')]`; `tab` focuses the card (card BINDINGS route to `handle_key`), and after the answer the prompt regains focus with its text intact. `esc` on the chat screen answers the card's default before it would interrupt. After `n`, the prompt placeholder becomes `say why (optional)…` until the next submit or the end of the turn. A menu's custom row sets the prompt placeholder `your answer…`, and the next submit goes to `card.answer(text)` instead of sending a message. `on_turn_finished` and `close_request` call `answer_default()` on an open card. `RequestExpired` → `card.expire()` plus today's toast; the transcript status note is added only when no card was open.

- [ ] **Step 1: Failing tests** (helpers from `test_tui_chat.ScriptSession`; script items `ev('confirm', id='r1', nome='run_command', args={'command': 'git commit -am x'})` and `ev('menu', id='m1', question='Pick', options=['A', 'B'], allow_custom=True)`)

```python
async def test_approval_keys_map_to_replies(self):
    for key, reply in (('y', 'yes'), ('a', 'conversation'), ('n', 'no'), ('escape', 'no')):
        ...  # send a turn with the confirm event, press key, assert session.answers == [reply]
        # and the card's plain is one line starting with '✓' / '✗'

async def test_card_keys_do_not_eat_typed_text(self):
    # blocking turn; type 'hello' while it runs; confirm event arrives; press 'y'
    # → prompt text 'helloy', no answer yet; press 'backspace', 'tab', 'y' → answers == ['yes'],
    # prompt text 'hello', prompt focused

async def test_menu_digit_and_custom_answer(self):
    # '2' → 'B'; second run: down, down, enter on the custom row, type 'C', enter → answers == ['C'],
    # and no extra turn was sent

async def test_cancel_with_open_card_replies_default_once(self):
    # confirm arrives, press escape twice (card default, then interrupt) → answers == ['no'] exactly

async def test_expired_request_collapses_card(self):
    # post RequestExpired('r1') → card.plain == 'expired', reply sent once with 'no'

async def test_theme_switch_with_card_and_group(self):
    # tool group + open card; app.theme = 'verna-light'; await pause; plain texts unchanged; no exception
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** `cards.py`, the app wiring and `PromptInput` routing; delete the modal classes and their CSS.
- [ ] **Step 4: Run `tests.test_tui_modals tests.test_tui_chat tests.test_tui_integration`, expect PASS.**
- [ ] **Step 5: Commit** `"TUI: approvals and menus answered inline"`

---

### Task 9: Plan result card

**Files:**
- Modify: `App/tui/cards.py` (`PlanCard`), `App/tui/chat.py` (`turn_finished`), `App/tui/app.py` (`active_card` also returns it)
- Test: `tests/test_tui_chat.py`

**Interfaces:**
- Consumes: `Card` (Task 8), `PlanChecklist.steps`.
- Produces: `class PlanCard(Card)` with `__init__(steps: list[tuple[str, str | None]], on_answer)`; keys `y→'go'`, `n→'keep'`; `hint_keys()` → `[('y', 'go, in auto'), ('n', 'keep planning')]`.

Every finished plan-mode turn (`app.mode == 'plan'`, status `completed`) mounts a `PlanCard` titled `proposed plan` after the answer, listing the turn's last `PlanChecklist` steps numbered `1…`, or only the keys when there are none. `'go'` → `app.mode = 'auto'` then send exactly `Go ahead with the plan.` as a message; `'keep'` → collapse to `'→ kept planning'`, focus the prompt. Resolved `'go'` text: `'→ going ahead in auto'`.

- [ ] **Step 1: Failing tests**: plan-mode turn with a plan event → `PlanCard` with 2 numbered steps; press `y` → `app.mode == 'auto'` and `session.calls[1]['text'] == 'Go ahead with the plan.'`; plan-mode turn without steps → card shows only keys; press `n` → no second call; chat-mode turn → no `PlanCard`.
- [ ] **Step 2–4: Run FAIL → implement → PASS.**
- [ ] **Step 5: Commit** `"TUI: plan-mode turns end with a go / keep planning card"`

---

### Task 10: Glance replaces the side panel

**Files:**
- Create: `App/tui/glance.py` (moves `Services`, `context_lines`, `short_folder` from `side.py`)
- Delete: `App/tui/side.py`
- Modify: `App/tui/app.py` (`side_info` regrouped; `side_pref`, `side_visible`, `action_toggle_side` → `glance_open`, `action_toggle_glance`; bindings `ctrl+g` and `ctrl+b`; `TUI_COMMAND_HELP` adds `('glance', '', 'session details, changes and running commands (ctrl+g)')`, `/side` kept as an alias), `App/tui/chat.py` (compose, `update_side` removed), `App/tui/theme.tcss`, `App/tui/palette.py` (entry renamed `Glance`, key `ctrl+g`)
- Test: `tests/test_tui_glance.py`; remove side-panel tests from `tests/test_tui_chat.py`

**Interfaces:**
- Consumes: `empty_prompt_key` (Task 8), `refresh_info` (Task 6), `work.diff_counts` (Task 4).
- Produces: `glance_columns(info: dict) -> list[tuple[str, list[str]]]` (pure) and `class GlanceSheet(Widget)` with `show(info: dict) -> None`, `plain`.

`side_info()` keys after this task: `title`, `context` (lines), `cached` (int|None), `cache_miss` (str|None, from the last round), `changes` (list of `(state, path, added, removed)`; added/removed None until diffs load), `services` (lines), `model`, `backend`, `effort`, `permission`, `mode`, `skills`, `engine`, `folder` (`folder:branch`), `version`. Columns: `CONTEXT` (meter line, `used of max`, `N% cached last round`, `re-read: {cache_miss}` or `no re-reads`), `CHANGES  N files` (`{state letter} {path}  +A −R`, then `d diff   u undo`), `RUNNING` (service lines or `nothing now`), `SESSION` (`model · backend`, `effort X`, `permission X`, `X mode`, `N skills on`, `engine X`, folder, `verna X`). `GlanceSheet` is a widget in `ChatScreen` between transcript and plan strip (`display` toggled; the transcript shrinks rather than dims, a plan-level simplification of the spec's "dimmed" so the prompt keeps focus without a modal screen), `verna-sheet` background, header row `─── glance ─── esc close ───`, grid of 4 columns (2 below `NARROW_WIDTH`). Prompt keeps focus. While open: `esc` closes it (before card default and interrupt), `d` → `action_changes`, `u` → `action_undo` via `empty_prompt_key`. Opening it fetches `client.changes(diffs=True)` off the UI thread to fill the counts.

- [ ] **Step 1: Failing tests**: `glance_columns(sample_info)` → four titles in order and every value of `sample_info` (except `title`) appears in some line; chat test: `ctrl+g` shows `GlanceSheet`, `esc` hides it, `ctrl+b` shows it, prompt stays focused; `d` with empty prompt opens the Changes view; at 80 columns the sheet's grid has 2 columns.
- [ ] **Step 2–4: Run FAIL → implement → PASS.**
- [ ] **Step 5: Commit** `"TUI: Glance sheet replaces the side panel"`

---

### Task 11: One finder

**Files:**
- Create: `App/tui/finder.py`
- Modify: `App/tui/app.py` (`ENABLE_COMMAND_PALETTE = False`, `COMMANDS` removed, `ctrl+p` → prefill `/`, `ctrl+l` and `/sessions` → prefill `#`, `@` → finder; `open_file_finder`, `_open_sessions` removed), `App/tui/widgets.py` (delete `CommandHints`; `PromptInput` sends query changes and ↑↓/tab/enter/esc to the finder while it is open), `App/tui/chat.py`, `App/tui/screens.py`, `App/tui/palette.py` (keep `entries`, `DESCRIPTIONS`; delete the `VernaCommands` provider), `App/tui/pickers.py` (delete `SessionsModal`, `FileFinderModal`; keep `match_score`, `list_files`, `_when`)
- Test: `tests/test_tui_finder.py`; delete `tests/test_tui_autofill.py` and the palette-provider tests in `tests/test_tui_palette.py` once their cases are covered

**Interfaces:**
- Consumes: `palette.entries(app)`, `pickers.match_score`, `pickers.list_files`, `pickers._when`, `session.client.conversations(folder)`.
- Produces:
  - `@dataclass(frozen=True) class FinderItem: kind: str; value: str; label: str; detail: str = ''; current: str = ''; shortcut: str = ''`.
  - `trigger(text: str, cursor: tuple[int, int]) -> tuple[str, str] | None` → (scope, query): text `'/xyz'` with no space → `('all', 'xyz')`; text starting `'#'` → `('conversations', rest)`; an `@word` ending at the cursor → `('files', word)`; anything else, including `'/model qfn'`, → None.
  - `results(scope, query, commands, files, conversations, changed=frozenset()) -> list[tuple[str, list[FinderItem]]]`: groups `commands`, `files`, `conversations` in that order, empty groups left out; ranked by `match_score`; limits 8 per group in its own scope, 3 for files and conversations in `'all'`; in `'all'` an empty query lists commands only.
  - `command_items(app) -> list[FinderItem]` (current value for `/model` = `model · backend`, for `/mode` = the mode).
  - `class FinderSheet(Widget)`: `show(groups, query: str, scanning: bool) -> None`, `move(step: int) -> None`, `selected() -> FinderItem | None`, `hide() -> None`.

Behaviour (spec, The finder): sheet above the dock, `verna-sheet` background, header `─── {query} ─── ↑↓ choose   tab complete   enter run ───`, group labels in `verna-faint`, selected row on `verna-highlight` with `g('you')` mark. Enter: command → `run()` of its `Entry` (commands that need text prefill `/name `); file → replace the `@word` with `@path `; conversation → run `/resume {id}`. Tab: complete into the prompt. Esc: hide, keep the text. Files load once per app in a background thread (`list_files`), conversations once per screen visit; while files load, the files group shows one row `scanning…`. Matched letters are bold.

- [ ] **Step 1: Failing tests**

```python
class FinderTests(unittest.TestCase):
    def test_trigger(self):
        self.assertEqual(finder.trigger('/mo', (0, 3)), ('all', 'mo'))
        self.assertIsNone(finder.trigger('/model qfn', (0, 10)))
        self.assertEqual(finder.trigger('#harn', (0, 5)), ('conversations', 'harn'))
        self.assertEqual(finder.trigger('look at @mod', (0, 12)), ('files', 'mod'))

    def test_results_grouping(self):
        groups = finder.results('all', 'mo', COMMANDS, ['App/tui/modals.py'], CONVS)
        self.assertEqual([name for name, _ in groups], ['commands', 'files', 'conversations'])
        self.assertEqual(groups[0][1][0].value, '/model')
```

Pilot tests: typing `/mo` shows the sheet with `/model` selected and enter opens the model picker; `ctrl+p` on an empty prompt prefills `/`; `ctrl+l` prefills `#` and lists the session's conversations; `@mod` + enter leaves `@App/tui/modals.py ` in the prompt; `test_finder_while_scanning` (patch `list_files` to block on an Event: commands show immediately, files group shows `scanning…`, release → files appear).

- [ ] **Step 2–4: Run FAIL → implement → PASS.**
- [ ] **Step 5: Commit** `"TUI: one finder for commands, files and conversations"`

---

### Task 12: Pickers and dialogs as bottom sheets

**Files:**
- Modify: `App/tui/pickers.py` (`ListModal.compose`: header row), `App/tui/changes.py`, `App/tui/modals.py` (`HelpModal`), `App/tui/theme.tcss`
- Test: `tests/test_tui_changes.py`, `tests/test_tui_modals.py`

**Interfaces:**
- Produces: `sheet_header(title: str, hints, colours, width: int) -> Text` in `modals.py` (title left, keys right, `g('h')` filling between), used by `ListModal`, `ChangesModal`, `UndoModal`, `HelpModal`.

CSS: those screens `align: center bottom`; `.modal-card`/`.picker-card` width 100%, `max-width: 100%`, no rounded border, `border-top: solid $verna-faint`, background `$verna-sheet`. Contents and behaviour unchanged.

- [ ] **Step 1: Failing test**: open `/theme` picker, F1 and `/changes` in turn; for each, the card's `region.bottom == app.size.height` and its first row's plain text starts with the title and ends with the last hint.
- [ ] **Step 2–4: Run FAIL → implement → PASS.**
- [ ] **Step 5: Commit** `"TUI: pickers and dialogs slide up as sheets"`

---

### Task 13: Home screen

**Files:**
- Create: `App/tui/greetings.py`
- Delete: `App/tui/logo.py`
- Modify: `App/tui/screens.py` (`HomeScreen` rewritten; `Logo`, `TIPS`, `HINTS`, `TIP_SECONDS` removed; new `git_clean`), `App/tui/app.py` (`empty_prompt_key` handles `1`–`3` on home; remove `verna-ver`/`verna-na` variables), `App/tui/widgets.py` (`PALETTE`), `App/tui/theme.tcss`
- Test: `tests/test_tui_home.py`

**Interfaces:**
- Consumes: `HintLine` (Task 6), `FinderSheet` (Task 11), `empty_prompt_key` (Task 8), `pickers._when`.
- Produces: `GREETINGS: tuple[str, ...]` (about 20 lines in Verna's voice: dry, playful, one sentence each, English; the builder writes them, e.g. `"Back again. The tests won't fail on their own, I suppose."`); `pick_greeting(rng: random.Random) -> str`; `recent_rows(conversations: list[dict], n: int = 3) -> list[tuple[str, str, str]]` → `(id, title, '{when} · {N} messages')` (drop the count part when unknown); `git_clean(folder: str) -> bool | None` (`git status --porcelain` empty; None outside a repo).

Layout (spec, Home screen; sketch screen 1): top row `◆ verna` left, `model · backend` right; greeting in italics; finder; dock with placeholder `What are we doing?`; hint line (home idle copy); `pick up where you left off` (faint) with up to 3 rows `1  title    when · N messages` and `   all conversations  ctrl+l`, hidden when there are none; night-shift line; bottom row `{folder}  {branch} ✓` (✓ in `success` only when clean) left, `1–N resume   f1 keys` right (just `f1 keys` with no conversations). Keys `1`–`3` with an empty prompt run `/resume {id}`. Conversations load in a worker (`client.conversations(folder)`).

- [ ] **Step 1: Failing tests**: `recent_rows` on 4 conversations returns 3 rows with `'· 12 messages'`; `pick_greeting(random.Random(1)) in GREETINGS`; Pilot: home shows the greeting, `◆ verna`, three recent rows from a `FakeClient.conversations` stub; pressing `2` sends `/resume <id of second>`; typing `2` after `x` types it; no conversations → no `pick up where you left off` and footer right is `f1 keys`; no `Logo` widget exists.
- [ ] **Step 2–4: Run FAIL → implement → PASS.**
- [ ] **Step 5: Commit** `"TUI: home screen with a greeting and recent conversations"`

---

### Task 14: Key list, README, full pass

**Files:**
- Modify: `App/tui/modals.py` (`KEYS`), `README.md` (TUI section: sidebar, Ctrl+B, palette, logo mentions at the lines that describe them, about lines 268–336 and 548)
- Test: `tests/test_tui_modals.py`

`KEYS` gains `('Ctrl+G / Ctrl+B', 'glance: session details, changes, running commands')`, `('/  @  #', 'finder: commands, files, conversations (Ctrl+P = /, Ctrl+L = #)')`, `('y / a / n, 1–9', 'answer the card waiting on you (Tab first if you are typing)')`, `('1–3', 'home: resume a recent conversation')`; the `Ctrl+B side panel` and `Ctrl+P command palette` rows are replaced by those.

- [ ] **Step 1: Failing test**: `HelpModal().text` contains `'Ctrl+G'`, `'finder'`, `'1–3'` and not `'side panel'`.
- [ ] **Step 2–4: Run FAIL → implement → PASS.**
- [ ] **Step 5: Full suite**: `.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"` → all pass.
- [ ] **Step 6: Manual check**: run `verna` in Windows Terminal at ~160 and at 80 columns, and with `--ascii`; walk home → a turn with tools → an approval → Glance → finder → plan mode, comparing against the sketch. Note anything that differs from the spec.
- [ ] **Step 7: Commit** `"TUI: key list and README for the redesign"`
