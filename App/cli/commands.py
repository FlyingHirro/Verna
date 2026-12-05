"""CLI slash commands, `@path` mentions and `!command` shell escapes."""
import codecs
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, NamedTuple, Optional

from App.cli.client import HostError, HostLost

_MENTION = re.compile(r'(?<!\S)@(\S+)')
_TRAIL = '.,;:!?)]}\'"'
SHELL_TIMEOUT = 600


# --- mentions -------------------------------------------------------------------

def parse_mentions(text: str, folder: str):
    """Pull `@path/to/file` mentions that resolve to existing files out of text.

    Only the mention token and one adjacent space are removed; whitespace elsewhere
    (indentation in pasted code, double spaces) is kept as typed."""
    files = []

    def resolve(token):
        if not any(c in token for c in '/\\.'):
            return None
        for cand in (token, token.rstrip(_TRAIL)):
            if not cand:
                continue
            path = os.path.abspath(os.path.join(folder, cand))
            if os.path.isfile(path):
                return path, token[len(cand):]
        return None

    out, pos = [], 0
    for m in _MENTION.finditer(text):
        found = resolve(m.group(1))
        if not found:
            continue
        path, tail = found
        if path not in files:
            files.append(path)
        start, end = m.start(), m.end()
        before = text[pos:start]
        after_space = end < len(text) and text[end] == ' '
        if (tail or not after_space) and before.endswith(' '):
            before = before[:-1]
        elif not tail and after_space:
            end += 1
        out.append(before + tail)
        pos = end
    out.append(text[pos:])
    return ''.join(out), files


# --- shell escape ---------------------------------------------------------------

class ShellResult(NamedTuple):
    output: str
    code: int


def _console_code_page() -> int:
    try:
        import ctypes
        return int(ctypes.windll.kernel32.GetConsoleOutputCP())
    except Exception:
        return 0


def _oem_code_page() -> int:
    try:
        import ctypes
        return int(ctypes.windll.kernel32.GetOEMCP())
    except Exception:
        return 0


def decode_output(raw: bytes) -> str:
    """UTF-8 first; else the console's (or the system OEM) code page, never raising."""
    raw = raw or b''
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        text = None
        for cp in (_console_code_page(), _oem_code_page()):
            if not cp or cp == 65001:
                continue
            try:
                codecs.lookup(f'cp{cp}')
            except LookupError:
                continue
            text = raw.decode(f'cp{cp}', errors='replace')
            break
        if text is None:
            text = raw.decode('utf-8', errors='replace')
    return text.replace('\r\n', '\n')


def _kill_tree(proc):
    """End the shell and everything it started (a grandchild may hold our pipes open)."""
    try:
        subprocess.run(['taskkill', '/T', '/F', '/PID', str(proc.pid)], stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def _drain(proc):
    try:
        out, _ = proc.communicate(timeout=5)
        return out or b''
    except (subprocess.TimeoutExpired, ValueError, OSError):
        for pipe in (proc.stdout,):
            try:
                pipe and pipe.close()
            except OSError:
                pass
        return b''


def run_shell(cmd: str, folder: str, timeout: float = SHELL_TIMEOUT) -> ShellResult:
    """Run `cmd` through the shell in `folder` without stdin; stdout and stderr interleaved."""
    proc = subprocess.Popen(cmd, shell=True, cwd=folder, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT)
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        text = decode_output(_drain(proc)).rstrip('\n')
        note = f'Command timed out after {timeout:g} seconds.'
        return ShellResult(f'{text}\n{note}' if text else note, 124)
    except BaseException:  # Ctrl+C while waiting: never leave the command running.
        _kill_tree(proc)
        _drain(proc)
        raise
    return ShellResult(decode_output(out), proc.returncode)


# --- slash commands -------------------------------------------------------------

@dataclass
class ReplContext:
    """What a command may touch: the session (and its client), the app's status
    numbers (ctx_used, ctx_max, rate, ...), an optional picker
    ``pick(title, labels) -> index | None`` for interactive choices, and an optional
    ``say(text)`` for progress shown before a slow command finishes."""
    session: Any
    state: dict = field(default_factory=dict)
    pick: Optional[Callable[[str, list], Optional[int]]] = None
    say: Optional[Callable[[str], None]] = None


@dataclass
class CommandResult:
    output: str = ''
    exit: bool = False
    send: Optional[str] = None      # Text to send as a turn.
    autonomous: bool = False
    refresh: bool = False           # Model/skills/state may have changed.


PASSTHROUGH = ('skills', 'skill')

HELP = """Commands
  /help                    show this help
  /model [name|unload]     list models (current marked *), switch, or unload
  /effort [level]          show or set the thinking level for this session
  /permissions [level]     show or set this session's permission level
  /sandbox [on|off]        show or set the sandbox for autonomous runs (global)
  /skills, /skill <name>   list or activate skills; /skill off [name] releases
  /tools                   list available tools
  /new, /clear             start a new conversation in this folder
  /resume [id]             pick a conversation from this folder
  /rename <title>          rename the conversation
  /auto <task>             run an autonomous task (Esc cancels)
  /deep                    toggle deep research for the next message
  /status                  engine, model, context, queue, project, permission
  /context                 context usage
  /history                 reprint the conversation
  /exit, /quit             leave

Input
  @path/to/file            attach a file;  @name selects a tool or skill
  !command                 run a shell command here; its output goes with your next message

Keys
  Enter send · Shift+Enter, Alt+Enter, Ctrl+J newline · Esc or Ctrl+C interrupt
  Ctrl+C twice or Ctrl+D exit · Ctrl+T show thinking · Ctrl+O expand last tool result
  Up/Down history · Tab complete"""


def _set(obj, name, value):
    try:
        setattr(obj, name, value)
    except AttributeError:
        pass


def current_conversation(session):
    cid = getattr(session, 'conversation_id', None)
    return cid if cid is not None else getattr(session.client, 'conversation_id', None)


def owner_label(connection) -> str:
    if getattr(connection, 'owner', None) == 'desktop':
        return 'desktop'
    return 'this terminal' if getattr(connection, 'owned', None) else 'another terminal'


def model_label(path_or_name) -> str:
    if not path_or_name:
        return 'no model'
    text = str(path_or_name)
    return Path(text).stem if text.lower().endswith('.gguf') else text


def _when(ts) -> str:
    try:
        return time.strftime('%Y-%m-%d %H:%M', time.localtime(float(ts)))
    except (TypeError, ValueError, OverflowError, OSError):
        return ''


def _cmd_help(ctx, arg):
    return CommandResult(HELP)


def _model_names(m):
    path = str(m.get('path') or '')
    return [str(m.get('name') or ''), Path(path).stem, Path(path).name, path]


DESKTOP_MODEL_NOTE = 'This also changes the model in the Verna desktop app.'


def _desktop_note(ctx):
    """Model changes are global: say so when the desktop app hosts the engine."""
    return [DESKTOP_MODEL_NOTE] if getattr(ctx.session.connection, 'owner', None) == 'desktop' else []


def _is_strata(item) -> bool:
    return isinstance(item, dict) and item.get('backend') == 'strata'


def _switch_model(ctx, model):
    client = ctx.session.client
    label = model.get('name') or model_label(model['path'])
    if _is_strata(model):  # Saving a preset is instant; Strata starts it with the next message.
        client.set_model(model['path'])
        return CommandResult('\n'.join([f'Switched to the Strata preset {label}. It starts with the next message; '
                                        'a different preset already started from the Strata app must be stopped there first.']
                                       + _desktop_note(ctx)), refresh=True)
    if ctx.say:
        ctx.say(f'Loading {label}…')
    result = client.set_model(model['path'])
    lines = [f'Switched to {label}.'] + _desktop_note(ctx)
    options = result.get('thinking') if isinstance(result, dict) else None
    effort = getattr(ctx.session, 'effort', None)
    if effort and isinstance(options, list) and effort not in {o.get('value') for o in options if isinstance(o, dict)}:
        _set(ctx.session, 'effort', None)
        lines.append(f'Effort {effort} is not offered by this model; using its default.')
    return CommandResult('\n'.join(lines), refresh=True)


def _cmd_model(ctx, arg):
    client = ctx.session.client
    if arg.lower() == 'unload':
        result = client.unload_model()
        if _is_strata(result) and not result.get('stopped'):
            text = 'Verna did not start the Strata model, so it keeps running; stop it in the Strata app.'
        elif _is_strata(result):
            text = 'Strata model stopped. It starts again with the next message.'
        else:
            text = 'Model unloaded. It loads again with the next message.'
        return CommandResult('\n'.join([text] + _desktop_note(ctx)), refresh=True)
    data = client.models() or {}
    models = [m for m in (data.get('models') or []) if isinstance(m, dict) and m.get('path')]
    if _is_strata(data) and data.get('error'):
        return CommandResult(str(data['error']))
    if not models:
        return CommandResult('No Strata presets found. Save one in the Strata app first.' if _is_strata(data)
                             else 'No models found in the Verna model library.')
    if not arg:
        labels = [('* ' if m.get('selected') else '  ') + str(m.get('name') or model_label(m['path']))
                  + (f"  (Strata preset{': ' + str(m['model']) if m.get('model') else ''})" if _is_strata(m)
                     else f"  ({Path(m['path']).name})") for m in models]
        if ctx.pick:
            index = ctx.pick('Choose a model', labels)
            if index is None:
                return CommandResult('')
            return _switch_model(ctx, models[index])
        return CommandResult('Models (current marked *):\n' + '\n'.join(labels)
                             + '\nUse /model <name> to switch, /model unload to free memory.')
    wanted = arg.lower()
    exact = [m for m in models if wanted in (n.lower() for n in _model_names(m))]
    matches = exact or [m for m in models if any(wanted in n.lower() for n in _model_names(m)[:2])]
    if not matches:
        return CommandResult(f"No model matches '{arg}'. Type /model to list them.")
    if len(matches) > 1:
        names = ', '.join(str(m.get('name') or model_label(m['path'])) for m in matches)
        return CommandResult(f"Several models match '{arg}': {names}.")
    return _switch_model(ctx, matches[0])


def _cmd_effort(ctx, arg):
    data = ctx.session.client.thinking() or {}
    options = [o for o in data.get('options') or [] if isinstance(o, dict) and o.get('value')]
    values = [str(o['value']) for o in options]
    current = getattr(ctx.session, 'effort', None) or data.get('current')
    if not options:
        return CommandResult('This model does not offer thinking levels.')
    if not arg:
        return CommandResult(f"Effort: {current or 'default'}. Available: {', '.join(values)}.")
    wanted = arg.lower()
    for o in options:
        if wanted in (str(o['value']).lower(), str(o.get('label') or '').lower()):
            _set(ctx.session, 'effort', o['value'])
            return CommandResult(f"Effort set to {o['value']} for this session.", refresh=True)
    return CommandResult(f"Unknown effort level {arg}. Choose: {', '.join(values)}.")


def _cmd_permissions(ctx, arg):
    from tools import permissions
    levels = permissions.LEVELS
    if not arg:
        return CommandResult(f'Permission level for this session: {ctx.session.permission} '
                             f'(global default: {permissions.get_level()}).\n'
                             f"Levels: {', '.join(levels)}.")
    level = arg.lower().replace('-', '_').replace(' ', '_')
    if level not in levels:
        return CommandResult(f"Unknown permission level {arg}. Choose: {', '.join(levels)}.")
    _set(ctx.session, 'permission', level)  # Session only; the global setting is never written.
    return CommandResult(f'Permission level set to {level} for this session.', refresh=True)


def _cmd_sandbox(ctx, arg):
    from tools import sandbox
    state = sandbox.state()
    if arg:
        choice = arg.strip().lower()
        if choice not in {'on', 'off'}:
            return CommandResult(f'Unknown choice {arg}. Use /sandbox on or /sandbox off.')
        if state['locked']:
            return CommandResult('VERNA_SANDBOX sets the sandbox for this process; unset it to change it here.')
        sandbox.set_enabled(choice == 'on')
        state = sandbox.state()
    word = 'on' if state['enabled'] else 'off'
    lines = [f'Sandbox for autonomous runs: {word}' + (' (set by VERNA_SANDBOX)' if state['locked'] else '') + '.']
    if state['enabled']:
        lines.append('Writes stay in the project folder; commands run confined '
                     f"({'available' if state['confinement'] == 'available' else 'unavailable: ' + state['confinement']}).")
    return CommandResult('\n'.join(lines), refresh=bool(arg))


def _cmd_tools(ctx, arg):
    tools = ctx.session.client.tools() or []
    lines = []
    for t in tools:
        desc = str(t.get('description') or '').strip().splitlines()
        first = desc[0] if desc else ''
        if len(first) > 90:
            first = first[:89] + '…'
        lines.append(f"  {t.get('name')}" + (f' — {first}' if first else ''))
    return CommandResult('Tools:\n' + '\n'.join(lines) if lines else 'No tools available.')


def _cmd_new(ctx, arg):
    result = ctx.session.client.conversation('new')
    _set(ctx.session, 'conversation_id', (result or {}).get('conversation_id'))
    ctx.state.pop('ctx_used', None)
    return CommandResult('Started a new conversation.', refresh=True)


def folder_notice(session, folder):
    """The line shown when a conversation belongs to another folder than the terminal's, else ''."""
    if not folder or not getattr(session, 'folder', None):
        return ''
    from App import cli_sessions
    try:
        if cli_sessions.same_folder(folder, session.folder):
            return ''
    except (OSError, ValueError):
        pass
    return f'This chat belongs to {folder}; tools will run there.'


def _open(ctx, cid, title=None):
    result = ctx.session.client.conversation('open', conversation_id=cid) or {}
    _set(ctx.session, 'conversation_id', result.get('conversation_id', cid))
    ctx.state.pop('ctx_used', None)
    name = f"'{title}'" if title else f'conversation {cid}'
    lines = [f'Resumed {name}. Type /history to reprint it.', folder_notice(ctx.session, result.get('folder'))]
    return CommandResult('\n'.join(line for line in lines if line), refresh=True)


def _message_count(client, cid):
    try:
        return int(client.history(cid, offset=10 ** 9).get('total'))
    except (HostError, HostLost, TypeError, ValueError, AttributeError):
        return None


def _cmd_resume(ctx, arg):
    session = ctx.session
    if arg:
        try:
            cid = int(arg)
        except ValueError:
            return CommandResult(f'{arg} is not a conversation id. Type /resume to pick one.')
        return _open(ctx, cid)
    convs = session.client.conversations(session.folder) or []
    if not convs:
        return CommandResult('No conversations in this folder yet.')
    convs = convs[:30]
    labels = []
    for c in convs:
        count = _message_count(session.client, c['id']) if ctx.pick else None
        extra = f' · {count} messages' if count is not None else ''
        labels.append(f"{c.get('titulo') or 'Untitled'} · {_when(c.get('atualizado_em'))}{extra} · #{c['id']}")
    if not ctx.pick:
        return CommandResult('Conversations in this folder:\n' + '\n'.join('  ' + l for l in labels)
                             + '\nUse /resume <id> to open one.')
    index = ctx.pick('Resume a conversation', labels)
    if index is None:
        return CommandResult('')
    return _open(ctx, convs[index]['id'], convs[index].get('titulo'))


def _cmd_rename(ctx, arg):
    if not arg:
        return CommandResult('Usage: /rename <title>')
    result = ctx.session.client.conversation('rename', title=arg)
    return CommandResult(f"Renamed to '{(result or {}).get('title', arg)}'.")


def _cmd_auto(ctx, arg):
    if not arg:
        return CommandResult('Usage: /auto <task>')
    return CommandResult(send=arg, autonomous=True)


def _cmd_deep(ctx, arg):
    on = not bool(getattr(ctx.session, 'deep_next', False))
    _set(ctx.session, 'deep_next', on)
    return CommandResult('Deep research is on for the next message.' if on else 'Deep research is off.')


def _ctx_line(ctx, state=None):
    used, mx = ctx.state.get('ctx_used'), ctx.state.get('ctx_max')
    if mx is None and state:
        mx = state.get('context')
    if used is None:
        return f'unknown / {mx}' if mx else 'unknown'
    if mx:
        return f'{used} / {mx} tokens ({100 * used / mx:.0f}%)'
    return f'{used} tokens'


def _cmd_status(ctx, arg):
    session, client = ctx.session, ctx.session.client
    state = client.state() or {}
    project = getattr(client, 'project', None)
    rows = [
        ('Engine', owner_label(session.connection)),
        ('Host', getattr(client, 'base_url', '')),
        ('Backend', 'Strata' if state.get('backend') == 'strata' else 'llama.cpp'),
        ('Model', model_label(state.get('model')) + ('' if state.get('loaded') else ' (not loaded)')),
        ('Effort', getattr(session, 'effort', None) or 'default'),
        ('Permission', session.permission),
        ('Context', _ctx_line(ctx, state)),
        ('Queue', str(state.get('queue_length', 0))),
        ('Folder', session.folder),
        ('Project', (project or {}).get('name') or 'none'),
        ('Conversation', str(current_conversation(session) or 'new')),
    ]
    skills = ctx.state.get('skills')
    if skills:
        rows.append(('Skills', ', '.join(skills)))
    return CommandResult('\n'.join(f'{k + ":":<14}{v}' for k, v in rows))


def _cmd_context(ctx, arg):
    line = f'Context: {_ctx_line(ctx)}'
    if isinstance(ctx.state.get('rate'), (int, float)):
        line += f"\nLast speed: {ctx.state['rate']:g} tok/s"
    return CommandResult(line)


def _cmd_history(ctx, arg):
    cid = current_conversation(ctx.session)
    if cid is None:
        return CommandResult('No messages yet.')
    page = ctx.session.client.history(cid) or {}
    names = {'user': 'You', 'assistant': 'Verna'}
    lines = []
    if page.get('has_more'):
        lines.append(f"(showing the last {len(page.get('items') or [])} of {page.get('total')} messages)")
    for item in page.get('items') or []:
        role = item.get('role')
        if role not in names or not str(item.get('content') or '').strip():
            continue
        lines.append(f"{names[role]}: {str(item['content']).strip()}\n")
    return CommandResult('\n'.join(lines).rstrip() or 'No messages yet.')


def _cmd_exit(ctx, arg):
    return CommandResult(exit=True)


COMMANDS = {
    'help': _cmd_help, 'model': _cmd_model, 'effort': _cmd_effort, 'permissions': _cmd_permissions,
    'sandbox': _cmd_sandbox,
    'tools': _cmd_tools, 'new': _cmd_new, 'clear': _cmd_new, 'resume': _cmd_resume, 'rename': _cmd_rename,
    'auto': _cmd_auto, 'deep': _cmd_deep, 'status': _cmd_status, 'context': _cmd_context,
    'history': _cmd_history, 'exit': _cmd_exit, 'quit': _cmd_exit,
}
NAMES = sorted(list(COMMANDS) + list(PASSTHROUGH))


def dispatch(line: str, ctx: ReplContext) -> Optional[CommandResult]:
    """Run a CLI slash command. None when `line` is not one (plain text, or a core
    command such as /skills and /skill that goes to Verna unchanged)."""
    text = line.strip()
    if not text.startswith('/') or len(text) < 2 or text[1].isspace():
        return None
    name, arg = (text[1:].split(None, 1) + [''])[:2]  # `/auto\nfix x`, `/model\tname` work too.
    name, arg = name.lower(), arg.strip()
    if name in PASSTHROUGH:
        return None
    handler = COMMANDS.get(name)
    if handler is None:
        return CommandResult(f'Unknown command /{name}. Type /help.')
    try:
        return handler(ctx, arg)
    except HostError as exc:
        return CommandResult(f'Verna refused: {exc}')
