---
description: Author and install a new local Verna skill from a requested reusable workflow.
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
3. Write the file with `file_ops write`:

   ```markdown
   ---
   description: One line saying when to use this procedure.
   ---
   # <Title>

   1. First step as a direct instruction using available tool names.
   2. Constraints and edge cases that matter in practice.
   3. Verification step: how the result is checked before claiming success.
   ```

   Rules the loader enforces: first non-empty lines may form a `---` front-matter
   block whose only required key is `description:` (single line, quotes optional);
   everything after the closing `---` is the body injected into context on
   activation; an empty body or missing description falls back to the first
   heading (so still include both). Do not add YAML dependencies or extra keys.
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
