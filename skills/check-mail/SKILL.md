---
description: Use when Hiro asks to check, read, triage or answer email or Gmail: lists unread mail, replies only with approval, and reports what was done.
when: email, emails, e-mail, e-mails, gmail, inbox, caixa de entrada, unread, nao lidos, check mail, check my mail, responder email
---
# Check Mail

Use when Hiro asks to check mail, see what's new/unread, or handle incoming emails (reply, triage). The `gmail_manager` tool is the only email capability; it requires confirmation on every execution.

## Procedure

1. **List unreads.** Call `gmail_manager(action='list', query='is:unread', limit=20)`. If the first call reports a missing OAuth client file (`~/.verna/gmail_credentials.json`) or needs authorization, stop and tell Hiro what must be set up — do not invent credentials or retry in loops.
2. **Read each message worth acting on** with `gmail_manager(action='read', message_id=<id>)`. Keep sender, subject, date and a 1–2 sentence summary per mail. Do not read every unread in bulk if only some are relevant to the request; ask which ones matter when scope is ambiguous.
3. **Reply only with explicit approval.** Never mass-reply silently:
   - If Hiro named specific senders/subjects, reply only to those.
   - Otherwise present the list (sender + subject + one-line gist) via `interactive_menu` and let him pick which to answer, or get clear "reply to all" confirmation first.
   - Reply with `gmail_manager(action='reply', message_id=<id>, body=<text>)`. Drafts should be short, on-topic, signed as Verna for Hiro — include a line like "— sent by Verna on Hiro's behalf". Ask before sending anything sensitive (money, contracts, personal commitments).
4. **Report.** End with a compact report:
   - N unread found (list sender + subject each).
   - Per mail: replied (with thread ID from the result) / skipped / failed and why.
   - Any failures verbatim enough to diagnose; never present an error status as success.

## Constraints

- Verify every call's `ok`/`status`; HTTP acceptance alone is not proof the reply landed — rely on the returned message/thread IDs.
- One reply per thread per request unless told otherwise; if a send fails mid-way, re-check state before retrying so Hiro doesn't get double replies.
- Attachments: only mention them in the report; use `attachments`/`download_attachment` only when Hiro asks for files.
- If no unread mail exists, say exactly that — an empty inbox is a valid result.
