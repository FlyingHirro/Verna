---
description: Use when Hiro asks to create or edit a Verna skill, or to turn a repeated workflow into one: writes and validates skills/<name>/SKILL.md.
when: create a skill, new skill, make a skill, edit the skill, turn this into a skill, nova skill, criar skill, crie uma skill, criar uma skill, editar skill, transformar em skill
---
# Criar Skill

Skills are plain Markdown discovered from the application folder `skills/`. One
skill is either `skills/<name>/SKILL.md` or a single file `skills/<name>.md`, where
`<name>` matches lowercase letters/digits with `_` or `-`, 1..64 characters, no
accents (for example `depurar`, `revisar-codigo`). The loader in `tools/skills.py`
reads at most 6000 UTF-8 characters per skill; keep the whole file under that.

1. Clarify what repeated task the skill should encode and when it should apply.
   If the request already names the workflow, pick an identifier yourself: short,
   kebab-case, unique against existing skills (`file_ops list` on the skills folder).
2. Inspect one or two existing skills for style before writing: imperative steps,
   concrete constraints tied to real tools, no YAML beyond the description line.
   The description is how the model decides to activate the skill, so start it with
   "Use when ..." and name the situation, not the procedure. If an existing skill
   covers a nearby case, say in both descriptions which one applies when.
3. Write the file with `file_ops write`:

   ```markdown
   ---
   description: Use when <situation>: <what the workflow does>. (One line.)
   when: phrase one, phrase two, frase em portugues
   ---
   # <Title>

   1. First step as a direct instruction using available tool names.
   2. Constraints and edge cases that matter in practice.
   3. Verification step: how the result is checked before claiming success.
   ```

   `when:` lists comma-separated phrases (English and Portuguese, no accents
   needed, at most 24) that Verna matches against Hiro's message to suggest the
   skill. Pick phrases specific to the situation; single common words cause false
   suggestions. Add `auto: true` only if Hiro asks for the skill to activate itself
   on a match.
   Rules the loader enforces: first non-empty lines may form a `---` front-matter
   block whose only required key is `description:` (single line, quotes optional);
   everything after the closing `---` is the body injected into context on
   activation; an empty body or missing description falls back to the first
   heading (so still include both). Do not add YAML dependencies or keys beyond description, when and auto.
4. Prefer one skill per folder (`skills/<name>/SKILL.md`) so auxiliary reference
   files can live next to it and be read via the returned directory path.
5. Verify without reloading anything by hand: run `tools/skills.py catalog()` in a
   short python snippet (or check that the file appears in the next turn's skill
   list) and confirm no entry under "errors" for the new name, plus a readable
   description. Also verify character count <= 6000 with the same snippet.
6. After finishing the skill, load and call your verify_artifact tool on the created .MD
7. Report the file path, chosen identifier, description line, and note that new
   skills are discovered on the next request or tool call — no restart needed.

Do not grant extra permissions inside the body; a skill is trusted instructions
only. Do not execute scripts referenced by the skill automatically.
