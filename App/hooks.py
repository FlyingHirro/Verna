"""User lifecycle hooks: commands Hiro configures to run at points of a turn.

The protocol is the one Claude Code and Codex share, so hooks written for them mostly work:
the event goes to the command as JSON on stdin; exit code 2 blocks with stderr as the reason;
exit 0 may print JSON with "decision": "block" and "reason", and "additionalContext" (top level
or under "hookSpecificOutput") for the model. Any other exit code is a hook error: logged and
reported, never blocking.

Events: PreToolUse (may block the call), PostToolUse (may add feedback to the result),
UserPromptSubmit (may block the message or add context), Stop (receives the answer and the
evidence ledger; a block sends the model back to work, at most MAX_STOP_CONTINUATIONS times).

Hooks can only block or add context; they never grant a permission. They come from one global
file, config/hooks.json (VERNA_HOOKS_CONFIG overrides), never from a project folder: a cloned
repository must not be able to plant code that runs. That folder is Verna's own config, so the
model changing it already asks. Format:

  {"hooks": {"PreToolUse": [{"matcher": "run_command|file_ops",
                             "hooks": [{"type": "command", "command": "python check.py", "timeout": 30}]}]}}

"command" runs in PowerShell on Windows (/bin/sh elsewhere); "argv" (a list) runs directly.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import threading

from tools import execution_control

APP_ROOT = Path(__file__).resolve().parent.parent
EVENTS = ('PreToolUse', 'PostToolUse', 'UserPromptSubmit', 'Stop')
TOOL_EVENTS = ('PreToolUse', 'PostToolUse')
DEFAULT_TIMEOUT = 60
MAX_TIMEOUT = 600
MAX_OUTPUT = 64_000
MAX_CONTEXT = 4000
MAX_STOP_CONTINUATIONS = 2
BLOCK_EXIT_CODE = 2

_lock = threading.Lock()
_cache = {'key': None, 'config': {}, 'error': None}


class Outcome:
    __slots__ = ('blocked', 'reason', 'context', 'errors', 'ran')

    def __init__(self):
        self.blocked, self.reason, self.context, self.errors, self.ran = False, '', [], [], 0

    def as_dict(self):
        return {key: getattr(self, key) for key in self.__slots__ if getattr(self, key)}


def config_path():
    return Path(os.environ.get('VERNA_HOOKS_CONFIG') or APP_ROOT / 'config' / 'hooks.json')


def _validate(data):
    if not isinstance(data, dict) or not isinstance(data.get('hooks', {}), dict):
        raise ValueError('hooks.json must be an object with a "hooks" object')
    config = {}
    for event, groups in data.get('hooks', {}).items():
        if event not in EVENTS:
            raise ValueError(f'unknown hook event {event!r}; use one of {", ".join(EVENTS)}')
        if not isinstance(groups, list):
            raise ValueError(f'{event} must be a list of matcher groups')
        for group in groups:
            if not isinstance(group, dict) or not isinstance(group.get('hooks'), list):
                raise ValueError(f'each {event} entry needs a "hooks" list')
            matcher = group.get('matcher') or ''
            if not isinstance(matcher, str):
                raise ValueError(f'{event} matcher must be a string')
            pattern = re.compile(matcher) if matcher not in ('', '*') else None
            for hook in group['hooks']:
                if not isinstance(hook, dict) or hook.get('type', 'command') != 'command':
                    raise ValueError(f'{event} hooks must be {{"type": "command", ...}}')
                command, argv = hook.get('command'), hook.get('argv')
                if not ((isinstance(command, str) and command.strip()) or
                        (isinstance(argv, list) and argv and all(isinstance(a, str) for a in argv))):
                    raise ValueError(f'{event} hook needs a "command" string or an "argv" list')
                timeout = hook.get('timeout', DEFAULT_TIMEOUT)
                if type(timeout) not in (int, float) or not 0 < timeout <= MAX_TIMEOUT:
                    raise ValueError(f'hook timeout must be 1..{MAX_TIMEOUT} seconds')
                config.setdefault(event, []).append({'pattern': pattern, 'command': command,
                                                     'argv': argv, 'timeout': float(timeout)})
    return config


def load():
    """(hooks by event, configuration error or None); re-read when the file changes."""
    path = config_path()
    try:
        stat = path.stat()
        key = (str(path), stat.st_mtime_ns, stat.st_size)
    except OSError:
        key = (str(path), None, None)
    with _lock:
        if _cache['key'] == key:
            return _cache['config'], _cache['error']
        config, error = {}, None
        if key[1] is not None:
            try:
                config = _validate(json.loads(path.read_text(encoding='utf-8-sig')))
            except (OSError, ValueError, re.error) as exc:
                error = f'{path}: {exc}'
                print(f'[hooks] configuration ignored: {error}')
        _cache.update(key=key, config=config, error=error)
        return config, error


def configured(event):
    return bool(load()[0].get(event))


def _command(hook):
    if hook['argv']:
        return list(hook['argv'])
    if os.name == 'nt':
        return ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', hook['command']]
    return ['/bin/sh', '-c', hook['command']]


def _run_one(hook, payload, cwd):
    """(exit code, stdout, stderr); exit code None when it could not run or timed out."""
    from tools.owned_process import owned_process
    control = execution_control.current()
    timeout = control.remaining(hook['timeout']) if control else hook['timeout']
    env = {**os.environ, 'VERNA_HOOK_EVENT': payload['hook_event_name'], 'VERNA_PROJECT_DIR': str(cwd)}
    try:
        with owned_process(_command(hook), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, cwd=cwd, env=env) as proc:
            try:
                out, err = proc.communicate(json.dumps(payload, ensure_ascii=False, default=str).encode('utf-8'),
                                            timeout=timeout)
            except subprocess.TimeoutExpired:
                return None, '', f'hook timed out after {timeout:.0f}s'
    except OSError as exc:
        return None, '', f'hook could not start: {exc}'
    decode = lambda data: (data or b'')[:MAX_OUTPUT].decode('utf-8', errors='replace').strip()  # noqa: E731
    return proc.returncode, decode(out), decode(err)


def run(event, payload, cwd=None, tool_name=None):
    """Run every hook configured for ``event`` (matching ``tool_name`` for tool events)."""
    outcome = Outcome()
    config, error = load()
    if error:
        outcome.errors.append(error)
    hooks = [h for h in config.get(event, ())
             if event not in TOOL_EVENTS or h['pattern'] is None or h['pattern'].fullmatch(tool_name or '')]
    if not hooks:
        return outcome
    cwd = str(cwd or os.getcwd())
    payload = {'hook_event_name': event, 'cwd': cwd, **payload}
    for hook in hooks:
        execution_control.check()
        code, out, err = _run_one(hook, payload, cwd)
        outcome.ran += 1
        label = hook['command'] or ' '.join(hook['argv'])
        if code == BLOCK_EXIT_CODE:
            outcome.blocked, outcome.reason = True, (err or out or 'blocked by a hook')[:MAX_CONTEXT]
            break
        if code != 0:
            outcome.errors.append(f'{label[:80]}: ' + (err or f'exit code {code}')[:300])
            continue
        try:
            reply = json.loads(out) if out.startswith('{') else None
        except ValueError:
            reply = None
        if not isinstance(reply, dict):
            continue
        specific = reply.get('hookSpecificOutput') if isinstance(reply.get('hookSpecificOutput'), dict) else {}
        context = reply.get('additionalContext') or specific.get('additionalContext')
        if isinstance(context, str) and context.strip():
            outcome.context.append(context.strip()[:MAX_CONTEXT])
        decision = reply.get('decision') or specific.get('permissionDecision')
        if decision in ('block', 'deny'):
            outcome.blocked = True
            outcome.reason = str(reply.get('reason') or specific.get('permissionDecisionReason')
                                 or 'blocked by a hook')[:MAX_CONTEXT]
            break
    for problem in outcome.errors:
        print(f'[hooks] {event}: {problem}')
    return outcome
