---
description: Use when Hiro wraps up an everyday, non-project chat (that's all, bye, tchau): saves durable facts and preferences to memory. For a project/dev session use session-closure.
when: that's all for today, thats all for today, wrap up the chat, bye for now, goodbye, encerrar conversa, fim da conversa, tchau, ate amanha, por hoje e so
---
# Conversation End

Use this skill at the end of a day-to-day chat — when Hiro signals the conversation is wrapping up. Its job is memory bookkeeping: scan the entire context and progression of the chat, extract anything worth remembering long-term, and write it into personal memory with the `memory` tool.

## Procedure

1. **Review the whole chat.** Read back the conversation's progression — not just the last message. Track what was shared, happened, discovered and how everything evolved. A fact stated early and reinforced later is stronger than a one-off mention.

2. **Identify memory candidates.** Extract:
   - **Facts about Hiro**
   - **Facts learned from the user**
   - **Stated preferences**
   - **Conversation facts**
   - **Relationship facts**

3. **Filter strictly.** A candidate becomes a memory only if it is:
   - **Durable** — still true a month from now, not a passing mood or one-off task state.
   - **Non-transient** — skip temporary progress, narration, and anything already covered by an existing memory.

4. **Check before writing.** For each candidate, call `memory` with `action=search` (or `get`) to see if an equivalent memory exists:
   - No match → `action=set` with a clear key and a self-contained value.
   - Existing memory is stale or contradicted → `action=set` with the same key to update it.
   - Already accurate → skip it.
   - Hiro asked to forget something → `action=delete`.

5. **Write the memories.** Create them automatically — no need to ask Hiro for permission on each one. Values should be plain text, self-contained, and phrased so they make sense with zero chat context.

6. **Report.** Give Hiro a brief summary: which memories were created, which were updated, and which candidates were deliberately skipped (with a one-word reason, e.g. "transient", "secret", "already stored"). Keep it scannable.

## Constraints

- Inferences are fine. "Hiro seems to like X" is a valid memory when the chat backs it up; prefer stated facts, but don't wait for a perfect quote.
- No duplicates: always search before setting.
- Correcting a fact means updating the existing key, not stacking a second contradictory memory.
- Do not expand scope: this is a closure pass. No new tasks, no tool calls unrelated to memory.
- If nothing durable was said, say so — an empty report is a valid outcome.
- Always try to keep facts as detailed as possible.
- If an event happens multiple times, don't use the same memory; create a new one with a numerical identifier associated with it.

## Verification

The conversation is closed when: (a) every durable candidate was checked against existing memory, (b) all created/updated memories use clear keys and self-contained values, and (c) the report lists created, updated and skipped items.
