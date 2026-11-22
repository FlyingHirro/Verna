---
description: Use when Hiro asks to create or edit a Verna skill, or to turn a repeated workflow into one: writes and validates skills/<name>/SKILL.md.
when: create a skill, new skill, make a skill, edit the skill, turn this into a skill, nova skill, criar skill, crie uma skill, criar uma skill, editar skill, transformar em skill
---
# Criar Skill

Skills are plain Markdown discovered from the application folder `skills/`. One
skill is either `skills/<name>/SKILL.md` or a single file `skills/<name>.md`, where
`<name>` matches lowercase letters/digits with `_` or `-`, 1..64 characters, no
accents (for example `depurar`, `revisar-codigo`). The loader in `tools/skills.py`
reads at most 12000 UTF-8 characters per skill (`MAX_SKILL_CHARS`); up to four
skills totalling 32000 characters can be active at once.

## What makes a skill strong

A skill is worth writing when it carries knowledge the model would not apply on its
own. Before writing, gather that knowledge: the real commands and flags, the
failures already seen and their causes, the checks that prove success. Then:

- **Calibrate scope.** Say how the user's own words set the bar (a narrow fix stays
  narrow; "polished" or "release-ready" raises it) and that the user's constraints
  override the skill's defaults.
- **Be concrete.** Name Verna's real tools (`file_ops`, `execute_code`,
  `process_session`, `browser`, `analyze_image`, `agent_team`, `skills`) and give
  copyable commands with the exact flags that work. Use `python`, not `python3`.
- **Keep hard-won rules with their reason.** "Do X, because Y failed (measured Z)"
  lets the model handle the next case; a bare rule does not. Mark rules that prevent
  expensive or destructive mistakes in bold.
- **Plan for interruption.** For long or paid work: checkpoints, resume commands,
  what to do when a step fails, and when to stop and ask instead of retrying.
- **Define done.** List the evidence to collect and what the final report must
  contain (paths, IDs, commands run, what was observed, what failed). Forbid
  claiming success without that evidence.
- **Body vs references.** The body holds everything the model must follow every
  time; moving a required rule into an optional file lowers reliability on small
  models. Put long tables, API details and examples in `references/` with a
  "Read it when" table naming the trigger for each file. Cut repetition and
  narration, never required guidance, to fit the limit.
- **Coordinate.** If the skill works with others, name each sibling and when to use
  it, and say which skill owns the final verification. A coordinating skill should
  tell the model to release finished specialists (`skills` action `release`) so it
  is not evicted.
- **Address the runtime.** Refer to the skill's folder as `<this-skill-dir>`
  ("the directory in this skill's activation header"); anchor script paths to it,
  never to `../`, since commands run from the project folder. Scripts never run by
  themselves: they go through `execute_code`, which asks for confirmation, and
  command sessions end with the turn.

## Steps

1. Clarify what repeated task the skill should encode and when it should apply.
   If the request already names the workflow, pick an identifier yourself: short,
   kebab-case, unique against existing skills (`file_ops list` on the skills folder).
2. Read one or two strong existing skills for style (for example
   `threejs-3d-generator`, `threejs-game-director`, `empirical-debugging`), and
   collect the knowledge listed above from the request, the code or the docs.
3. Write the file with `file_ops write`:

   ```markdown
   ---
   description: Use when <situation>: <what the workflow does>. (One line, <=200 chars.)
   when: phrase one, phrase two, frase em portugues
   ---
   # <Title>

   <One sentence: the outcome this skill owns.>

   ## Scope            <- how the request sets the bar; user constraints win
   ## References       <- | File | Read it when |  (only if references exist)
   ## Workflow         <- numbered steps naming real tools and exact commands
   ## Rules            <- hard-won constraints, each with its reason
   ## Recovery         <- failures, resume, when to stop and ask
   ## Verification     <- evidence that proves the result
   ## Report           <- what the final answer contains
   ```

   Drop sections that do not apply; a short skill can be a few numbered steps.
   The description is how the model decides to activate the skill: start it with
   "Use when ...", name the situation rather than the procedure, and keep it at
   most 200 characters (longer text is cut off). If an existing skill covers a
   nearby case, say in both descriptions which one applies when.
   `when:` lists comma-separated phrases (English and Portuguese, no accents
   needed, at most 24) that Verna matches against Hiro's message to suggest the
   skill. Pick phrases specific to the situation; single common words cause false
   suggestions. Add `auto: true` only if Hiro asks for the skill to activate itself
   on a match.
   Rules the loader enforces: first non-empty lines may form a `---` front-matter
   block whose keys are read one line each, without YAML; only `description`,
   `when` and `auto` are used, so do not add others (such as `name`). Everything
   after the closing `---` is the body injected into context on activation; an
   empty body or missing description falls back to the first heading (so still
   include both).
4. Prefer one skill per folder (`skills/<name>/SKILL.md`) so `references/`,
   `scripts/` and `assets/` can live next to it and be read via the returned
   directory path. Test any helper script once with `execute_code`.
5. Verify with a short python snippet run from the application folder:
   `tools.skills.catalog()` shows no entry under "errors" for the new name and a
   readable description; `tools.skills.read(name)` shows the file under
   `MAX_SKILL_CHARS` and the parsed `when` list; `tools.skills.suggest(message)`
   returns the skill for two or three realistic messages and not for an unrelated
   one.
6. After finishing the skill, load and call your verify_artifact tool on the created .MD
7. Report the file path, chosen identifier, description line, character count,
   trigger test results, and note that new skills are discovered on the next request
   or tool call — no restart needed.

Do not grant extra permissions inside the body; a skill is trusted instructions
only. Do not execute scripts referenced by the skill automatically.
