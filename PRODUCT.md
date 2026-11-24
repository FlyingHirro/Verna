# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

The desktop app is HTML/CSS/JS (`App/ui/`) rendered in a pywebview window on
Windows, bridged to Python by `App/verna_ui_bridge.py`. The Android companion
(`android/`) is a separate native surface and is not covered by this record.

## Users

One user: Hiro, on his own Windows PC. There is no other audience, so the UI may
assume his habits and vocabulary and does not need onboarding or setup copy
written for strangers. Interface language is Brazilian Portuguese.

## Product Purpose

Verna is Hiro's personal AI assistant: a local agent that talks with him,
remembers him and does real work on his computer. Success means Hiro can hand
Verna a question or a job, from a quick ask to a long autonomous task, and trust
what comes back without leaving his machine.

## Positioning

What a hosted chatbot cannot truthfully claim, all at once:

- **Local and private.** Chat, vision, agents and memory embeddings run on GGUF
  models through llama.cpp on Hiro's own hardware; personal data stays on the PC.
- **Acts on the PC.** Files, apps, desktop control, browser, routines, event
  triggers, reminders, Gmail and other integrations, with approvals and undo.
- **Knows Hiro.** Persistent memory, conversation history, and learning from
  corrections through suggestions Hiro approves before they apply.
- **Has a personality.** Verna is sarcastic, playful, clever and efficient
  (`PERSONALIDADE` in `App/verna_core.py`), a companion rather than a neutral tool.

## Operating Context

The desktop UI is used in three ways, all of which future work must serve:

- **Open all day** beside other work, holding projects, conversations, tasks and
  pending approvals across long sessions.
- **Quick asks**: pop in for a question or command (Ctrl K and the composer)
  and leave.
- **Watching agents work**: autonomous tasks, plans, progress, activity, tool
  calls and approval requests that Hiro monitors and answers.

Hands-free voice (the "Verna" wake word, Ctrl+Alt+V, Piper speech) exists but is
not a primary way Hiro uses the desktop UI.

## Capabilities and Constraints

- Conversations with streaming, visible model thinking, interruption, branching,
  and Markdown/math rendering.
- Projects, workspace panels (tasks, results, inbox, reminders, routines,
  memories, Aprendizado suggestions), activity and context panels.
- Settings for the local model library, inference runtime, MCP servers,
  permissions, appearance and the mobile API.
- Permission levels with per-conversation approvals; actions can require Hiro's
  confirmation, and nothing learned applies without approval.
- Local inference speed and model size are real constraints: generation is slow
  compared to hosted models, and model loads and swaps take time the UI must show.
- `VERNA.md` is the canonical operating guide; `README.md` is the human overview
  of the whole project.

## Brand Commitments

- Name: **Verna**. Logo: `App/ui/verna-logo.png`.
- Voice: sarcastic, playful, deadpan, never hostile; does the work first and is
  funny around it. Short questions get short answers.
- UI copy is in Brazilian Portuguese.

## Evidence on Hand

- Real product: the running app, its source and its tests (`tests/`).
- Screenshots under `screenshots/` and `output/` (local, not committed).
- No external users, testimonials, metrics or public claims exist; none may be
  invented.

## Product Principles

1. **Built for one person.** Optimize for Hiro's repeated daily use over
   first-time discoverability.
2. **Trust through visibility.** What Verna is doing, what she did and what needs
   approval must always be legible; actions on the PC are never silent.
3. **Local is the point.** Never imply a cloud dependency; surface local-runtime
   state (model loaded, loading, busy) honestly.
4. **Personality without friction.** Verna's character shows in voice and
   details, never at the cost of speed or clarity in the work.
5. **Hiro stays in control.** Approvals, undo and approved-only learning are
   features to make clear, not obstacles to hide.
