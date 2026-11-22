---
description: Use when Hiro asks for a plan or for multi-step work on code, files or tasks: orders the work into verifiable steps and tracks them. For web research use research-planner.
when: make a plan, plan this, step by step, roadmap, multi-step, faca um plano, planeje, planejar, passo a passo, varias etapas
---
# Planear

1. Restate the requested outcome in one sentence and list concrete constraints,
   inputs and deliverables from the current request. Do not invent requirements;
   ask only when a missing answer blocks a sound next step.
2. Decompose the goal into discrete steps that each produce an inspectable result.
   Order them by dependency so no step assumes output of a later one. Keep the
   plan short — enough to sequence real work, not a novel nobody reads twice.
3. Mark the verification criterion for each step: how you will confirm it actually
   happened (file contents, test receipt, observed state), not "it ran".
4. Flag risks and unknowns up front: external services, irreversible actions,
   large scopes or anything needing Hiro's opt-in before proceeding.
5. For substantial tasks record the whole plan with `update_plan` and keep at most
   one step in progress; use `task_progress` too when an owning desktop task is active.
6. Execute step by step, inspecting each result and adapting the remaining steps.
   A completed step means its verification criterion passed, not that work was attempted.
7. Report the final outcome against the original goal: what was done, verified,
   and any pending steps or unresolved assumptions left open.
