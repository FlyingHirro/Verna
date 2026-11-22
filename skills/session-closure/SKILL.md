---
description: Use when Hiro wraps up a project/dev session: logs lessons and Hiro's rules in the project's VERNA.md and lists pending doc updates. For an everyday chat use conversation-end.
when: end the session, wrap up the session, close the session, session closure, encerrar sessao, encerrar a sessao, fechar a sessao, fim da sessao
---
# Session Closure

Use this skill at the end of a project development/building session — when Hiro signals the session is wrapping up, not mid-task. It is a bookkeeping pass: capture what was learned and decided so the next session, a month from now and cold, can pick up without re-deriving everything.

## Procedure

1. **Identify the project root.** Determine the absolute root directory of the project worked on in this session. All writes below go under that root.

2. **Log working lessons into `VERNA.md`.**
   - The file is `VERNA.md`, at the project root; create it if it does not exist. It is a persistent .md database of *how we work* — not a project changelog.
   - Read it first if it already has entries, so new ones do not duplicate existing ones.
   - Append (do not rewrite history) two kinds of entries:
     - **Repeated mistakes** — anything that went wrong and was corrected, especially patterns that recurred this session.
     - **Rules Hiro stated** — explicit constraints, preferences and instructions Hiro gave this session, quoted or faithfully paraphrased.
   - Each entry is short and self-contained, with a date and just enough session context to make sense of it.
   - Update or supersede an existing entry only when a rule has genuinely changed; never delete prior entries without Hiro's instruction.

3. **Extract decisions and new content as notes.**
   - Pull out the new decisions, facts and content produced this session.
   - Write each as a short, self-contained note — understandable *cold*, a month later, with no other context. No "as discussed above".
   - **Tag each note with the document it should update.** For example: `→ README.md`, `→ docs/architecture.md`, `→ config/llamacpp.json`, `→ (new doc)`. This is the handoff: the note tells the next session exactly where to apply it.
   - These notes go in the closure report to Hiro, and under a `## Pending updates` section in `VERNA.md` if Hiro wants them persisted there.

4. **Check the project's master instructions and context.**
   - Inspect the project's master instruction file(s) (root guide/README/instructions) and its context references.
   - Decide whether this session's work changed anything those documents should reflect: new conventions, changed scope, new files, retired decisions.
   - If an update is needed, flag it clearly. Make the edit only if this session's request authorized changes to those files; otherwise report it as "needs update" and leave it.

5. **Report to Hiro.**
   - Summarize: what was appended to `VERNA.md`, the extracted notes with their target documents, and which master documents need updating.
   - Keep it brief and scannable.

## Constraints

- `VERNA.md` lives at the project root and is append-mostly; never delete prior entries without Hiro's instruction.
- Notes must be self-contained — a reader a month later should get them cold.
- Every extracted note carries a target-document tag.
- Do not expand scope: this is a closure pass, not a place to start new work.
- Verify the current state of `VERNA.md` and any master documents before writing; never assume their contents.
- Only edit master instruction/context files when the session's request authorizes it; otherwise flag them as "needs update".

## Verification

The session is closed when: (a) `VERNA.md` at the project root exists and contains this session's lessons/rules (verified by re-reading it), (b) every extracted decision has a self-contained note with a target-document tag, and (c) the master-instruction/context check is reported with concrete findings.
