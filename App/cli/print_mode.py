"""Non-interactive `verna -p` mode."""
import json
import sys
from typing import TextIO

NO_PROMPT = 'print mode needs a prompt: verna -p "your question", or pipe text into it.'
EXIT_CODES = {"completed": 0, "error": 1, "incomplete": 3, "interrupted": 3, "cancelled": 130}


def _read_piped(stdin) -> str:
    try:
        if stdin is None or stdin.isatty():
            return ""
        return stdin.read() or ""
    except Exception:
        return ""


def run(options, session, stdout: TextIO, stdin: TextIO) -> int:
    piped = _read_piped(stdin)
    prompt = options.prompt or ""
    if piped.strip():
        prompt = f"{prompt}\n\n{piped}" if prompt else piped
    if not prompt.strip():
        print(f"verna: {NO_PROMPT}", file=sys.stderr)
        return 2
    fmt = options.output_format

    def on_event(event):
        if fmt == "stream-json":
            stdout.write(json.dumps(event, ensure_ascii=False) + "\n")
            stdout.flush()

    result = session.run_turn(
        prompt,
        autonomous=bool(options.autonomous),
        on_event=on_event,
        on_confirm=lambda request: "no",
        on_menu=lambda request: None,
    )

    if fmt in ("json", "stream-json"):
        payload = {"result": result.text, "status": result.status,
                   "conversation_id": getattr(session, "conversation_id", None)}
        if getattr(result, 'ledger', None) is not None:
            payload['ledger'] = result.ledger
        stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    else:
        stdout.write(result.text + "\n")
        if result.status not in ("completed", "cancelled"):
            print(f"verna: turn ended with status '{result.status}'", file=sys.stderr)
    stdout.flush()
    return EXIT_CODES.get(result.status, 1)
