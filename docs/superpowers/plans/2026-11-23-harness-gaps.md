# Harness Gaps Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Halve `VERNA.md`'s per-turn prompt cost, add a periodic approval-gated learning review that can propose skills, and report errors an edit just introduced back to the model.

**Architecture:** Two Verna-internal `VERNA.md` sections move into on-demand skills. A pure `tools/post_edit_check.py` module (checkers, baseline diff, a `track()` context manager) is wired into `VernaCore._executar_operacao` around the existing `file_undo.capture`. `App/learning.py` gains a turn counter, a review request and a `skill` suggestion kind; `WorkspaceFeatures._learn_from_turn` triggers it; the Aprendizado panel approves skills.

**Tech Stack:** Python 3.14, unittest, pyright 1.1.414 (in `.venv`), Node (`node --check`), SQLite workspace store, vanilla JS UI.

**Spec:** `docs/superpowers/specs/2026-11-23-harness-gaps-design.md`

## Global Constraints

- Run tests with `.\.venv\Scripts\python.exe -m unittest ...` from the repo root; full suite `-m unittest discover -s tests` must stay green.
- Nothing learned or written to `skills/` without Hiro's approval in the Aprendizado panel.
- Post-edit checks never fail, block or delay-past-timeout an edit; checker timeout **15 s**; severity `error` only; at most **10** new errors reported.
- Review cadence **every 10 completed user turns** per conversation; at most **2** suggestions per review; `skill` kind only when the reviewed window has **≥ 5** successful tool calls.
- `VERNA.md` must still contain `create-tool`, `run_tests`, `conversation_history`, `task_progress` (asserted by `tests/test_harness.py`).
- Skills: name must match `tools.skills.NAME`; file ≤ `tools.skills.MAX_SKILL_CHARS` (12000); catalog shows at most `MAX_SKILLS` (32).
- UI copy is Portuguese; code identifiers/new modules in English.
- Commit messages end with the session's `Co-Authored-By` / `Claude-Session` lines.

## Review Focus

1. Approving a learned skill when its name already exists or the catalog already holds 32 skills → clear refusal, nothing written (test in Task 4).
2. Paths with spaces/non-ASCII (the repo lives under `OneDrive\Desktop`) → checkers get argv lists and work (test in Task 2).
3. Checker missing, crashing or timing out → edit result unchanged except `diagnostics.status` = `unavailable`/`timeout` (test in Task 3).
4. An edit that *fixes* pre-existing errors → `status: clean`, `new: []`, `preexisting_count` reflects the baseline (test in Task 2).
5. Review model returns malformed JSON, or a turn is running/queued when the review is due → no suggestions, no exception, counter keeps counting (tests in Tasks 4 and 5).

---

### Task 1: Lean prompt — move Verna-internal sections into skills

**Files:**
- Create: `skills/verna-app/SKILL.md`, `skills/verna-integrations/SKILL.md`
- Modify: `VERNA.md` (lines 209–391 move out; pointer added; kept sections tightened)
- Test: `tests/test_harness.py` (add tests to `HarnessTests`)

**Interfaces:**
- Produces: skill names `verna-app`, `verna-integrations` (read via `tools.skills.read(name)`).

- [ ] **Step 1: Write the failing tests**

```python
def test_guide_is_lean_and_points_to_application_skills(self):
    text = harness.load_harness()
    self.assertLessEqual(len(text), 15000)
    self.assertIn('verna-app', text)
    self.assertIn('verna-integrations', text)
    for moved in ('Terminal CLI (`verna`', 'Discord: optional', 'Android 8+'):
        self.assertNotIn(moved, text)

def test_application_skills_hold_moved_sections_and_auto_suggest(self):
    from tools import skills
    app, integrations = skills.read('verna-app'), skills.read('verna-integrations')
    self.assertIn('Terminal CLI (`verna`', app['content'])
    self.assertIn('| Concern | Owning source |', app['content'])
    self.assertIn('VERNA_DATA_DIR', app['content'])
    self.assertIn('Discord: optional', integrations['content'])
    self.assertIn('Android 8+', integrations['content'])
    self.assertEqual(skills.suggest('muda o contexto do modelo gguf nas configurações')[0]['name'], 'verna-app')
    self.assertEqual(skills.suggest('configura o bot do discord')[0]['name'], 'verna-integrations')
```

- [ ] **Step 2: Run to verify they fail**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_harness -v`
Expected: the two new tests FAIL (skill not found / length > 15000).

- [ ] **Step 3: Move the sections**

- `verna-app`: "## Verna application: development and source map" + "## Models, data, desktop and integrations" up to and including the paragraph ending "(VERNA_TIMEZONE). Personal memory is global, editable/deletable and paginated." (current lines 209–352), verbatim.
- `verna-integrations`: the remaining paragraphs (Search/Gmail/Spotify/Blender, Discord, Android; lines 353–391), verbatim.
- Front matter in the existing format (see `skills/plan/SKILL.md`): `description: Use when Hiro asks about or changes Verna itself: …` and `when:` phrases in PT and EN. `verna-app` covers: verna, VERNA.md, código da verna, configurações, settings, modelo, gguf, llama, strata, contexto do modelo, cli, painel, desfazer, projeto, dados da verna. `verna-integrations` covers: discord, android, celular, gmail, spotify, blender, searxng, ffmpeg. Phrases must not overlap between the two.
- In `VERNA.md`, replace the removed text with a short "## Verna application" section (≤ 6 lines): Windows desktop, Python 3.14, local llama.cpp/Strata; app/tools paths come from the runtime; "Before reading or changing Verna's own source, setup, models, CLI or panels, read skill `verna-app`; for Discord, Android, Gmail, Spotify, Blender or search setup, read `verna-integrations`." Keep the sentence about the 40000-char guide limit and "Keep this guide compact".
- Tighten kept sections only where meaning is unchanged, to bring the guide to ~14000 chars (hard limit 15000 in the test).

- [ ] **Step 4: Run tests**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_harness tests.test_skills tests.test_tool_source_access tests.test_project_references tests.test_confirmation_gate -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add VERNA.md skills/verna-app skills/verna-integrations tests/test_harness.py
git commit -m "feat(harness): move Verna-internal guide sections into on-demand skills"
```

---

### Task 2: Post-edit checker module

**Files:**
- Create: `tools/post_edit_check.py`
- Test: `tests/test_post_edit_check.py`

**Interfaces:**
- Produces:
  - `checker_for(path: Path) -> str | None` — `'pyright'` for `.py`, `'node'` for `.js/.mjs/.cjs`, `'json'` for `.json`, else `None`.
  - `run_check(path: Path, timeout: float = 15.0) -> dict` — `{'checker': str, 'status': 'ok'|'unavailable'|'timeout', 'errors': [{'line': int (1-based), 'rule': str, 'message': str}]}`. Never raises.
  - `compare(checker: str, baseline: list[dict], after: dict) -> dict` — the `diagnostics` payload `{'checker', 'status': 'clean'|'new_errors'|'unavailable'|'timeout', 'new': [...≤10], 'preexisting_count': int}`.
  - `class BaselineCache` — `get(path: Path, sha256: str) -> list | None`, `put(path: Path, sha256: str, errors: list) -> None`; key `(os.path.normcase(resolved path), sha256)`, bounded to 256 entries.

- [ ] **Step 1: Write the failing tests** (temp dirs created with `tempfile.TemporaryDirectory(prefix='edit check ç ')` so paths contain a space and non-ASCII)

```python
def test_checker_selection(self):
    self.assertEqual([checker_for(Path(n)) for n in ('a.py', 'b.mjs', 'c.json', 'd.md')],
                     ['pyright', 'node', 'json', None])

def test_python_undefined_name_is_an_error_with_line(self):   # skipUnless pyright in .venv/Scripts
    path = self.write('m.py', 'x = 1\nprint(y)\n')
    report = run_check(path)
    self.assertEqual(report['status'], 'ok')
    self.assertEqual([(e['line'], e['rule']) for e in report['errors']], [(2, 'reportUndefinedVariable')])

def test_js_syntax_error(self):                                 # skipUnless shutil.which('node')
    report = run_check(self.write('a.js', 'function (\n'))
    self.assertEqual((report['status'], report['errors'][0]['rule']), ('ok', 'SyntaxError'))

def test_json_parse_error_line(self):
    report = run_check(self.write('c.json', '{\n  "a": 1,\n}\n'))
    self.assertEqual((report['status'], report['errors'][0]['line']), ('ok', 3))

def test_missing_checker_and_timeout_never_raise(self):
    with patch('tools.post_edit_check._pyright_path', return_value=None):
        self.assertEqual(run_check(self.write('m.py', 'x=1\n'))['status'], 'unavailable')
    with patch('tools.post_edit_check.subprocess.run', side_effect=subprocess.TimeoutExpired('pyright', 15)):
        self.assertEqual(run_check(self.write('m.py', 'x=1\n'))['status'], 'timeout')

def test_compare_reports_only_new_errors_ignoring_line_shifts(self):
    old = [{'line': 3, 'rule': 'r1', 'message': 'm1'}]
    after = {'checker': 'pyright', 'status': 'ok', 'errors': [{'line': 9, 'rule': 'r1', 'message': 'm1'},
                                                            {'line': 4, 'rule': 'r2', 'message': 'm2'}]}
    self.assertEqual(compare('pyright', old, after),
                     {'checker': 'pyright', 'status': 'new_errors',
                      'new': [{'line': 4, 'rule': 'r2', 'message': 'm2'}], 'preexisting_count': 1})

def test_fixing_errors_is_clean(self):
    after = {'checker': 'pyright', 'status': 'ok', 'errors': []}
    self.assertEqual(compare('pyright', [{'line': 1, 'rule': 'r', 'message': 'm'}], after)['status'], 'clean')

def test_new_errors_capped_at_ten(self):
    after = {'checker': 'json', 'status': 'ok', 'errors': [{'line': i, 'rule': 'r', 'message': str(i)} for i in range(15)]}
    self.assertEqual(len(compare('json', [], after)['new']), 10)
```

- [ ] **Step 2: Run to verify they fail**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_post_edit_check -v`
Expected: ImportError / FAIL.

- [ ] **Step 3: Implement `tools/post_edit_check.py`**

- `_pyright_path()`: `shutil.which('pyright', path=str(Path(sys.executable).parent))`, falling back to `shutil.which('pyright')`.
- pyright: `subprocess.run([exe, '--outputjson', str(path)], capture_output=True, text=True, encoding='utf-8', timeout=timeout, cwd=path.parent, creationflags=CREATE_NO_WINDOW on nt)`; parse stdout JSON `generalDiagnostics`, keep `severity == 'error'`, line = `range.start.line + 1`, rule = `rule` or `'error'`. Exit codes 0/1 are normal; unparsable output → `unavailable`.
- node: `[node, '--check', str(path)]`; non-zero exit → one error, rule `'SyntaxError'`, line parsed from the first `:<digits>` after the filename in stderr (default 1), message = the stderr line starting with `SyntaxError`.
- json: `json.loads(path.read_text('utf-8-sig'))`; `JSONDecodeError` → `lineno`, rule `'JSONDecodeError'`, `msg`.
- Any other exception → `unavailable`. Match key in `compare` is `(rule, message)` with multiplicity (a `Counter`), so a duplicated error counts as new.

- [ ] **Step 4: Run tests**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_post_edit_check -v`
Expected: PASS (pyright/node tests may report `skipped` only if the tool is absent).

- [ ] **Step 5: Commit**

```bash
git add tools/post_edit_check.py tests/test_post_edit_check.py
git commit -m "feat(tools): one-shot post-edit checkers with baseline diff"
```

---

### Task 3: Wire checks into tool execution

**Files:**
- Modify: `tools/post_edit_check.py` (add `track`), `App/verna_core.py:1578-1580` (around `file_undo.capture`) and `VernaCore.__init__` (cache attribute), `VERNA.md` (one line in "Tool contracts and verification")
- Test: `tests/test_post_edit_check.py` (add `TrackTests`)

**Interfaces:**
- Consumes: Task 2's `checker_for`, `run_check`, `compare`, `BaselineCache`.
- Produces: `track(name: str, args: dict, cache: BaselineCache)` — a context manager yielding `attach(result: str) -> str`. Active only when `name == 'file_ops'` with `action in {'write','append','edit'}` and not `dry_run`, or `name == 'write_file'`; path from `args['path']` via `Path(...).expanduser().absolute()`; checkable per `checker_for`. On enter: baseline = `[]` if the file doesn't exist, else cache hit by current sha256, else `run_check(...)['errors']` (a non-`ok` baseline run counts as `[]`). `attach`: if `tool_result.normalize(result)['status'] != 'ok'`, return `result` unchanged; else run the after-check, put the after errors in the cache under the new sha256, and return `tool_result.dumps(report)` with `report['data']['diagnostics'] = compare(...)` (wrap non-dict data as `{'output': data, 'diagnostics': ...}`, same pattern as `generated_tools` in `verna_core.py:1586-1590`). Inactive → `attach` is identity. Any exception inside `track`/`attach` → original result returned unchanged.
- `VernaCore` gets `self._edit_check_cache = post_edit_check.BaselineCache()` (conversation-scoped, my call), and dispatch becomes:

```python
with file_undo.capture(nome, args, verify), post_edit_check.track(nome, args, self._edit_check_cache) as attach:
    resultado = attach(dispatch(nome, args))
```

- [ ] **Step 1: Write the failing tests** (use real `tools.file_ops.run` as the dispatched call inside `track`)

```python
def test_edit_introducing_error_reports_only_it(self):
    path = self.write('m.py', 'import os\nprint(undefined_a)\n')
    cache = BaselineCache()
    args = {'action': 'edit', 'path': str(path), 'find': 'import os', 'replacement': 'import os\nprint(undefined_b)'}
    with track('file_ops', args, cache) as attach:
        out = tool_result.normalize(attach(file_ops.run(args)))
    d = out['data']['diagnostics']
    self.assertEqual((d['status'], [e['message'].split('"')[1] for e in d['new']], d['preexisting_count']),
                     ('new_errors', ['undefined_b'], 1))

def test_failed_dry_run_and_unchecked_files_are_untouched(self):
    md = self.write('n.md', 'a')
    for args in ({'action': 'edit', 'path': str(md), 'find': 'a', 'replacement': 'b'},
                 {'action': 'edit', 'path': str(self.write('x.json', '{}')), 'find': '{}', 'replacement': '[]', 'dry_run': True}):
        with patch('tools.post_edit_check.run_check') as checker, track('file_ops', args, BaselineCache()) as attach:
            raw = file_ops.run(args)
            self.assertEqual(attach(raw), raw)
        checker.assert_not_called()

def test_checker_crash_or_timeout_keeps_edit_result(self):
    path = self.write('c.json', '{}')
    args = {'action': 'write', 'path': str(path), 'text': '{"a": 1}'}
    with patch('tools.post_edit_check.run_check', return_value={'checker': 'json', 'status': 'timeout', 'errors': []}), \
         track('file_ops', args, BaselineCache()) as attach:
        out = tool_result.normalize(attach(file_ops.run(args)))
    self.assertEqual((out['status'], out['data']['diagnostics']['status']), ('ok', 'timeout'))
    with patch('tools.post_edit_check.run_check', side_effect=RuntimeError('boom')), \
         track('file_ops', args, BaselineCache()) as attach:
        raw = file_ops.run(args)
        self.assertEqual(attach(raw), raw)

def test_new_file_has_empty_baseline_and_cache_reuses_after_state(self):
    path = Path(self.dir, 'new.json')
    cache = BaselineCache()
    args = {'action': 'write', 'path': str(path), 'text': '{"a": 1}'}
    with track('file_ops', args, cache) as attach:
        attach(file_ops.run(args))
    with patch('tools.post_edit_check.run_check', wraps=post_edit_check.run_check) as checker, \
         track('file_ops', {**args, 'text': '{"a": 2}'}, cache) as attach:
        attach(file_ops.run({**args, 'text': '{"a": 2}'}))
    self.assertEqual(checker.call_count, 1)   # baseline came from the cache
```

- [ ] **Step 2: Run to verify they fail**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_post_edit_check -v`
Expected: `TrackTests` FAIL (`track` undefined).

- [ ] **Step 3: Implement `track`, wire it in `VernaCore`, add the `VERNA.md` line**

`VERNA.md` line (tool contracts section): "Successful edits of .py/.js/.json may return `diagnostics`: `new` lists errors the edit introduced (pre-existing ones are only counted). Fix new errors before finishing; `unavailable`/`timeout` means no check ran."

- [ ] **Step 4: Run tests**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_post_edit_check tests.test_harness tests.test_agent_power tests.test_repository_file_tools tests.test_file_undo -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add tools/post_edit_check.py App/verna_core.py VERNA.md tests/test_post_edit_check.py
git commit -m "feat(core): report errors introduced by edits in the tool result"
```

---

### Task 4: Learning review and skill suggestions (backend)

**Files:**
- Modify: `App/learning.py`
- Test: `tests/test_learning.py` (new `ReviewTests(Isolated)`; patch `tools.skills.SKILLS_DIR` to a temp dir)

**Interfaces:**
- Produces (all in `App/learning.py`):
  - constants `REVIEW_EVERY = 10`, `SKILL_MIN_TOOL_CALLS = 5`, `MAX_REVIEW_SUGGESTIONS = 2`
  - `count_turn(conversation_id: int) -> int` — increments and returns the persisted per-conversation count (store setting `'learning_turns'`, dict keyed by `str(conversation_id)`, keep the 200 most recent).
  - `review_due(count: int) -> bool` — `count > 0 and count % REVIEW_EVERY == 0`.
  - `REVIEW_SCHEMA` — `{'suggestions': [≤2 × {kind: none|fact|preference|skill, text, key, reason, name, description, when: [str], body}]}`.
  - `review_prompt(exchanges: list[dict], tools_summary: list[str], allow_skill: bool) -> str` — texts marked as data; `none` preferred when in doubt; skill only offered when `allow_skill`.
  - `review(exchanges, tools_summary, allow_skill, chat=None) -> list[dict]` — same `chat(prompt)` injection pattern as `extract`; malformed JSON → `[]`; returns ≤ 2 validated suggestions in the `extract` shape; skill items `{'kind': 'skill', 'text': description, 'name', 'when', 'body', 'reason'}` dropped when `not allow_skill`, the name is invalid per `tools.skills.NAME`, a skill of that name exists, or the rendered file would exceed `tools.skills.MAX_SKILL_CHARS`.
  - `approve(suggestion_id, text=None, body=None)` — new `skill` branch: `write_skill(name, description, when, body) -> Path`, returns `{'applied': 'skill', 'name': name}`.
  - `write_skill(name: str, description: str, when: list[str], body: str) -> Path` — writes `SKILLS_DIR/<name>/SKILL.md` as `---\ndescription: …\nwhen: a, b\n---\n<body>\n`; raises `ValueError` (Portuguese message) if the name is invalid or exists, or the catalog already holds `MAX_SKILLS` skills; after writing, `tools.skills.read(name)` must succeed or the folder is removed and the error re-raised.

- [ ] **Step 1: Write the failing tests**

```python
def test_turn_counter_and_cadence(self):
    counts = [learning.count_turn(7) for _ in range(10)]
    self.assertEqual(counts[-1], 10)
    self.assertEqual([learning.review_due(c) for c in (9, 10, 20, 0)], [False, True, True, False])

def test_review_parses_drops_skill_when_not_allowed_and_caps(self):
    raw = json.dumps({'suggestions': [
        {'kind': 'skill', 'text': 'Deploy the site', 'name': 'deploy-site', 'description': 'Use when deploying',
         'when': ['deploy'], 'body': '# Deploy\n1. Build', 'reason': 'r'},
        {'kind': 'fact', 'text': 'Hiro uses Windows 11', 'key': 'os', 'reason': 'r'},
        {'kind': 'preference', 'text': 'Answer briefly.', 'reason': 'r'}]})
    got = learning.review([], [], allow_skill=False, chat=lambda p: raw)
    self.assertEqual([s['kind'] for s in got], ['fact', 'preference'])
    self.assertEqual(len(learning.review([], [], allow_skill=True, chat=lambda p: raw)), 2)

def test_review_survives_malformed_output(self):
    self.assertEqual(learning.review([], [], allow_skill=True, chat=lambda p: 'not json {'), [])

def test_approved_skill_is_written_and_readable(self):
    item = learning.suggest({'kind': 'skill', 'text': 'Use when deploying', 'name': 'deploy-site',
                             'when': ['deploy site'], 'body': '# Deploy\n1. Build', 'reason': 'r'}, 'review')
    self.assertEqual(learning.approve(item['id'], body='# Deploy\n1. Build\n2. Upload'),
                     {'applied': 'skill', 'name': 'deploy-site'})
    skill = skills.read('deploy-site')
    self.assertIn('2. Upload', skill['content'])
    self.assertEqual(skill['when'], ['deploy site'])

def test_skill_approval_refuses_existing_name_and_full_catalog(self):
    (self.skills_dir / 'plan').mkdir(); (self.skills_dir / 'plan' / 'SKILL.md').write_text('---\ndescription: x\n---\nx')
    with self.assertRaises(ValueError):
        learning.write_skill('plan', 'd', ['p'], 'b')
    for i in range(skills.MAX_SKILLS):
        (self.skills_dir / f's{i}.md').write_text('---\ndescription: x\n---\nx')
    with self.assertRaises(ValueError):
        learning.write_skill('fresh-one', 'd', ['p'], 'b')
    self.assertFalse((self.skills_dir / 'fresh-one').exists())
```

- [ ] **Step 2: Run to verify they fail**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_learning -v`
Expected: new tests FAIL (attributes missing).

- [ ] **Step 3: Implement the functions above in `App/learning.py`** (inference call mirrors `extract`: `think=False`, `format=REVIEW_SCHEMA`, `temperature 0.1`, `num_predict 900`). Update the module docstring to mention the periodic review and skill suggestions.

- [ ] **Step 4: Run tests**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_learning tests.test_skills -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add App/learning.py tests/test_learning.py
git commit -m "feat(learning): periodic review with approval-gated skill suggestions"
```

---

### Task 5: Trigger the review and approve skills in the panel

**Files:**
- Modify: `App/workspace_features.py:133-155` (`_learn_from_turn`) and `:547` (`learning_approve` passes `args.get('body')`), `App/ui/workspace.js` (`renderLearning`, ~line 115–132), `VERNA.md` (one clause in the memory paragraph: periodic reviews may also suggest skills; only Hiro's approval writes them)
- Test: `tests/test_learning.py` (`TurnHookTests`)

**Interfaces:**
- Consumes: Task 4's `count_turn`, `review_due`, `review`, `suggest`, `SKILL_MIN_TOOL_CALLS`; `tools.action_log.list_actions(conversation_id, limit=100)`; `tools.inference_queue.QUEUE` (`active`, `waiting`); `conversation_store.pagina_mensagens(cid, None, 20)`.
- Produces: `WorkspaceFeatures._review_due_conversation(conversation_id) -> threading.Thread | None` (started thread or `None` when skipped).

`_learn_from_turn` flow: correction path unchanged (no early `return` before the counter); then `count = learning.count_turn(cid)`; if `learning.review_due(count)` call `_review_due_conversation(cid)`. That method skips (returns `None`) when `QUEUE.active or QUEUE.waiting`; otherwise starts a daemon thread named `verna-learning-review` that builds `exchanges` from the last 20 messages (role + content clipped to 1500 chars), `tools_summary` from actions with `started >=` the first of those messages' timestamps (or the 100 most recent if timestamps are unavailable) as `"tool: status"`, sets `allow_skill = sum(a['status'] == 'returned' for a in actions) >= SKILL_MIN_TOOL_CALLS`, calls `learning.review(...)`, `suggest(item, 'review')` for each, and fires `lessonSuggested` like the correction path. Exceptions are printed with the `[learning]` prefix and swallowed.

UI: a pending item with `kind === 'skill'` shows its `name`, editable description (existing text field) and an editable `body` textarea, submit label **"Criar skill"**, sending `{id, text, body}`; toast "Skill criada". Facts/preferences unchanged.

- [ ] **Step 1: Write the failing tests**

```python
def test_tenth_turn_starts_review_with_tool_evidence(self):
    cid = self.conversation_with(12)   # helper: alternating user/assistant messages
    with mock.patch.object(learning, 'count_turn', return_value=10), \
         mock.patch('tools.action_log.list_actions', return_value=[{'tool': 'file_ops', 'status': 'returned'}] * 5), \
         mock.patch.object(learning, 'review', return_value=[{'kind': 'fact', 'text': 'Hiro uses tabs', 'key': 'k', 'reason': 'r'}]) as review:
        self.run_hook(self.api(), cid, 'qual o próximo passo?')
    self.assertTrue(review.call_args.kwargs.get('allow_skill', review.call_args.args[2]))
    self.assertEqual(learning.listing()['pending'][0]['text'], 'Hiro uses tabs')

def test_not_due_or_busy_queue_skips_review(self):
    cid = self.conversation_with(4)
    with mock.patch.object(learning, 'review') as review:
        with mock.patch.object(learning, 'count_turn', return_value=9):
            self.run_hook(self.api(), cid, 'oi')
        with mock.patch.object(learning, 'count_turn', return_value=10), \
             mock.patch('tools.inference_queue.QUEUE.active', 1):
            self.run_hook(self.api(), cid, 'oi')
    review.assert_not_called()

def test_correction_on_a_review_turn_still_extracts(self):
    cid = self.conversation_with(4)
    with mock.patch.object(learning, 'count_turn', return_value=10), \
         mock.patch.object(learning, 'extract', return_value=None) as extract, \
         mock.patch.object(learning, 'review', return_value=[]) as review:
        self.run_hook(self.api(), cid, 'Prefiro respostas curtas')
    extract.assert_called_once(); review.assert_called_once()

def test_approve_endpoint_passes_body(self):
    with mock.patch.object(learning, 'approve', return_value={'applied': 'skill', 'name': 'x'}) as approve:
        self.api().workspace('learning_approve', {'id': 'i', 'text': 't', 'body': 'b'})   # adapt to the dispatcher's real entry point
    approve.assert_called_once_with('i', 't', 'b')
```

- [ ] **Step 2: Run to verify they fail**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_learning -v`
Expected: new `TurnHookTests` FAIL; the two existing hook tests still PASS.

- [ ] **Step 3: Implement the flow, endpoint change, UI and `VERNA.md` clause**

- [ ] **Step 4: Run tests and the UI checks**

Run: `.\.venv\Scripts\python.exe -m unittest tests.test_learning tests.test_frontend_quality -v`
Expected: all PASS.

- [ ] **Step 5: Full suite and compile**

Run: `.\.venv\Scripts\python.exe -m unittest discover -s tests` and `.\.venv\Scripts\python.exe -m compileall -q App tools tests`
Expected: `OK` and no output.

- [ ] **Step 6: Commit**

```bash
git add App/workspace_features.py App/ui/workspace.js VERNA.md tests/test_learning.py
git commit -m "feat(learning): run the periodic review and approve skills in Aprendizado"
```
