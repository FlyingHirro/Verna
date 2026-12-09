"""Confirmed shell/argv execution with turn-owned sessions and bounded output."""
import json
import sys
import re
import os
import shutil
from pathlib import Path
from tools import process_session
from tools.toolkit_support import result

WINDOWS = os.name == 'nt'
COMMANDS = {
    "list_processes": ["tasklist"] if WINDOWS else ["ps", "-eo", "pid,ppid,user,%cpu,%mem,etime,comm"],
    "ip_config": ["ipconfig"] if WINDOWS else ["ip", "address"],
    "gpu_status": ["nvidia-smi"],  # harmless no-op message on AMD systems without it
}


def posix_shell():
    """The shell 'auto' means off Windows: bash, or sh where bash is not installed."""
    return 'bash' if shutil.which('bash') else 'sh'


# What the model is told about shell text. The Windows wording is the one the harness was
# tuned with; elsewhere commands run in bash, so `&&` and the usual bash syntax just work.
SHELL_TEXT = ("Shell text runs in Windows PowerShell 5.1 by default: `&&` is not a separator there (use `;`, "
              "or shell='bash' for Git Bash). " if WINDOWS else
              "Shell text runs in bash by default. ")
# Off Windows each text is shorter than the Windows one: schemas are re-sent every round.
SHELL_CHOICES = "auto = Windows PowerShell 5.1; bash/sh = Git Bash." if WINDOWS else "auto = bash."
TTY_TEXT = "Use a real Windows ConPTY terminal. " if WINDOWS else "Use a real terminal (pty). "
# A command still running after this many seconds keeps running in the background
# (the result carries its session_id) instead of being killed. ``timeout`` is the hard limit.
FOREGROUND_SECONDS = 120
DEFAULT_HARD_LIMIT = 1800

# pip install accepts package specs here, not arbitrary pip options/commands.
_PACKAGE_SPEC = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(?:\[[A-Za-z0-9_,.-]+\])?(?:[<>=!~]+[A-Za-z0-9.*+_-]+)?$")

EXECUTION_PROPERTIES = {
    'expect': {'type': 'object', 'additionalProperties': False,
               'description': 'Checked by the harness instead of a separate verification step; unmet = failure.',
               'properties': {'exit_code': {'type': 'integer'}, 'contains': {'type': 'string'},
                              'not_contains': {'type': 'string'}, 'tests_pass': {'type': 'boolean'}}},
    'tty': {'type': 'boolean', 'description': TTY_TEXT + 'stdout is merged UTF-8 VT output; stderr is included there. Default false (pipes).'},
    'rows': {'type': 'integer', 'minimum': 2, 'maximum': 300},
    'cols': {'type': 'integer', 'minimum': 10, 'maximum': 500},
    'resources': {'type': 'object', 'description': 'Optional declared filesystem effects for concurrent execution. read/write path arrays resolve under cwd. Declare every touched path; read/read and disjoint scopes may overlap. Cooperative coordination, not an OS sandbox. Omit for global exclusive execution.',
                  'properties': {kind: {'type': 'array', 'items': {'type': 'string', 'minLength': 1}, 'maxItems': 64}
                                 for kind in ('read', 'write')}, 'additionalProperties': False},
}

SCHEMA = {
    "type": "function",
    "function": {
        "name": "run_command",
        "description": (
            "Run a shell command or an argv array locally with filesystem/network access; requires confirmation. "
            + SHELL_TEXT +
            "Prefer argv for programs. Use cwd for the working directory. "
            "A command still running after 2 minutes keeps running in the background and returns its session_id "
            "(files stay editable); use process_session to poll or terminate it. For dev servers and watchers "
            "set ready (or yield_time_ms) to return sooner. Check running, exit_code and timed_out. "
            "pip_install installs packages into the project's own .venv."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                **EXECUTION_PROPERTIES,
                "command": {
                    "type": "string",
                    "description": "Shell command text, or an existing preset name. Supply exactly one of command or argv.",
                },
                "packages": {
                    "type": "string",
                    "description": "Space-separated PyPI package specs, required for pip_install (example: google-api-python-client google-auth-oauthlib).",
                },
                "argv": {"type":"array", "items":{"type":"string"}, "minItems":1,
                         "description":"Execute this argument array directly, without shell interpretation."},
                "shell": {"type":"string", "enum":["auto", "powershell", "pwsh", "cmd", "bash", "sh"],
                          "description":SHELL_CHOICES},
                "cwd": {"type":"string", "description":"Working directory; defaults to the active project."},
                "env": {"type":"object", "additionalProperties":{"type":"string"},
                        "description":"Environment overrides; inherited environment is preserved."},
                "timeout": {"type":"number", "minimum":1, "maximum":1800,
                            "description":"Hard limit in seconds (default 1800); the command is killed after it."},
                "yield_time_ms": {"type":"integer", "minimum":0, "maximum":10000},
                "ready": {"type":"string",
                          "description":"Return once ready: 'port:5173' (accepts TCP) or 'log:<regex>' (output matches)."},
                "max_output_chars": {"type":"integer", "minimum":256, "maximum":64000, "default":32000},
                "expected_exit_codes": {"type":"array", "items":{"type":"integer"}, "minItems":1, "maxItems":32,
                                        "description":"Exit codes to treat as success; default [0]. For grep no-match use [0,1]."},
            },
            "required": [],
        },
    },
}


def project_python(folder):
    """The interpreter of the project's own virtual environment, or None."""
    base = Path(folder).expanduser()
    for name in ('.venv', 'venv', 'env'):
        for candidate in (base / name / 'Scripts' / 'python.exe', base / name / 'bin' / 'python'):
            if candidate.is_file():
                return candidate
    return None


def git_bash():
    """Git for Windows' bash, never the WSL launcher in System32 (another filesystem)."""
    candidates = []
    git = shutil.which('git')
    if git:
        root = Path(git).resolve().parents[1]
        candidates += [root / 'bin' / 'bash.exe', root / 'usr' / 'bin' / 'bash.exe']
    for base in (os.environ.get('ProgramFiles'), os.environ.get('ProgramFiles(x86)'), os.environ.get('LOCALAPPDATA')):
        if base:
            candidates += [Path(base) / 'Git' / 'bin' / 'bash.exe', Path(base) / 'Programs' / 'Git' / 'bin' / 'bash.exe']
    found = shutil.which('bash')
    if found:
        candidates.append(Path(found))
    for candidate in candidates:
        lowered = str(candidate).lower()
        if candidate.is_file() and 'system32' not in lowered and 'windowsapps' not in lowered:
            return candidate
    return None


_POWERSHELL_PARSE_ERROR = ('is not a valid statement separator', 'Missing expression after',
                           'Unexpected token', 'The string is missing the terminator')


def _powershell_could_not_parse(report):
    """PowerShell rejected the text before running any of it (so retrying elsewhere is safe)."""
    stderr = str(report.get('stderr') or '')
    return (not report.get('running') and report.get('exit_code') not in (None, 0)
            and 'ParserError' in stderr and any(mark in stderr for mark in _POWERSHELL_PARSE_ERROR))


def _json_argv(command):
    """A command string that is really a JSON argv array, e.g. '["python", "-m", "pytest"]'."""
    if not command.startswith('['):
        return None
    try:
        value = json.loads(command)
    except ValueError:
        return None
    if isinstance(value, list) and value and all(isinstance(item, str) and item for item in value):
        return value
    return None


_QUOTED_PROGRAM = re.compile(r'''^\s*(["'])([^"']*(?:[\\/][^"']*|\.(?:exe|cmd|bat|com|ps1)))\1(?=\s|$)''', re.I)


def _call_quoted_program(command):
    """PowerShell reads `"C:/x/python.exe" -m pytest` as a string followed by junk; `&` runs it."""
    if _QUOTED_PROGRAM.match(command) and not command.lstrip().startswith('&'):
        return '& ' + command.lstrip()
    return command


def _same_command(command, argv):
    """`python -m x` and ['C:/venv/python.exe', '-m', 'x'] are one command; anything else conflicts."""
    import shlex
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and a for a in argv):
        return False
    try:
        tokens = shlex.split(command.replace('\\', '/'))
    except ValueError:
        return False
    # python, python3 and python3.13 name one interpreter (Linux has no plain python.exe).
    stem = lambda program: re.sub(r'(?<=python)[\d.]+$', '', Path(program.replace('\\', '/')).stem.lower())  # noqa: E731
    return bool(tokens) and stem(tokens[0]) == stem(argv[0]) and tokens[1:] == [a.replace('\\', '/') for a in argv[1:]]


def shell_argv(command, shell='auto'):
    if shell == 'auto':
        shell = 'powershell' if os.name == 'nt' else posix_shell()
    if shell in {'powershell', 'pwsh'}:
        command = _call_quoted_program(command)
        binary = 'powershell.exe' if shell == 'powershell' else 'pwsh'
        encoding = '[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new(); $OutputEncoding = [Console]::OutputEncoding; '
        return [binary, '-NoProfile', '-NonInteractive', '-Command', encoding + command]
    if shell == 'cmd':
        if os.name != 'nt':
            raise ValueError('cmd is available only on Windows')
        return [os.environ.get('COMSPEC', 'cmd.exe'), '/d', '/s', '/c', command]
    if shell in {'sh', 'bash'}:
        binary = git_bash() if os.name == 'nt' else shutil.which(shell)
        if binary is None:
            raise ValueError(f'{shell} is not installed' + (' (Git for Windows provides it)' if os.name == 'nt' else ''))
        return [str(binary), '-c', command]
    raise ValueError('Unsupported shell; use auto, powershell, pwsh, cmd, bash or sh')


def execution_options(args):
    cwd = args.get('cwd') or os.getcwd()
    if not isinstance(cwd, str):
        raise ValueError('cwd must be a directory path')
    cwd = str(Path(cwd).expanduser().resolve())
    if not os.path.isdir(cwd):
        raise ValueError('cwd does not exist or is not a directory: ' + cwd)
    overrides = args.get('env', {})
    if not isinstance(overrides, dict) or any(not isinstance(k, str) or not k or '=' in k or '\0' in k
                                            or not isinstance(v, str) or '\0' in v for k, v in overrides.items()):
        raise ValueError('env must map valid environment names to text values')
    env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUNBUFFERED='1')
    env.update(overrides)
    return cwd, env


def _launch(argv, timeout, args=None):
    args = args or {}
    cwd, env = execution_options(args)
    return process_session.launch(argv, cwd, env, timeout, args, foreground=min(timeout, FOREGROUND_SECONDS))


def _execute(argv, timeout, args=None):
    return process_session.encode_report(_launch(argv, timeout, args))


def run(args: dict) -> str:
    command = args.get('command', '')
    argv = args.get('argv')
    if not isinstance(command, str):
        raise ValueError('command must be text')
    command = command.strip()
    note = None
    if command and argv is not None:
        if not _same_command(command, argv):
            raise ValueError('Supply exactly one of command or argv')
        # Both name the same command: run argv instead of refusing (a refusal costs a model round).
        command, note = '', 'Both command and argv were given; ran argv and ignored command.'
        args = {**args, 'command': ''}
    timeout = process_session.number(args, 'timeout', DEFAULT_HARD_LIMIT, 1, 1800)
    if argv is None and _json_argv(command):
        argv, command = _json_argv(command), ''
        args = {**args, 'argv': argv, 'command': ''}
    elif isinstance(argv, list) and len(argv) == 1 and isinstance(argv[0], str) and _json_argv(argv[0].strip()):
        argv = _json_argv(argv[0].strip())  # argv=['["python", "-m", "pytest"]'] means that array
        args = {**args, 'argv': argv}
    if argv is not None:
        if not isinstance(argv, list) or not argv or any(not isinstance(a, str) or '\0' in a for a in argv) or not argv[0]:
            raise ValueError('argv must be a nonempty array of strings without NUL characters')
        if note is None:
            return _execute(argv, timeout, args)
        report = _launch(argv, timeout, args)
        report['note'] = note
        return process_session.encode_report(report)
    if not command or len(command) > 100000 or '\0' in command:
        raise ValueError('command is required (maximum 100000 characters, no NUL)')
    if command == 'pip_install':
        packages = str(args.get('packages', '')).split()
        if not packages:
            return 'Error: pip_install requires package names.'
        if any(not _PACKAGE_SPEC.fullmatch(package) for package in packages):
            return 'Error: invalid package spec; pass names/version constraints only, no pip options.'
        folder = args.get('cwd') or os.getcwd()
        python = project_python(folder)
        if python is None:
            return result({'status': 'error', 'error': (
                f'No project virtual environment in {folder} (.venv, venv or env). pip_install never installs '
                'into the interpreter Verna runs on. Create one first, e.g. run_command argv '
                '["python", "-m", "venv", ".venv"], then retry.')})
        return _execute([str(python), '-m', 'pip', 'install', *packages],
                        process_session.number(args, 'timeout', 300, 1, 1800), args)
    if command == 'gpu_status' and shutil.which('nvidia-smi') is None:
        return result({'status':'incomplete', 'error':'nvidia-smi is unavailable on this system. ' + (
            'Use gpu_stats for Windows GPU counters; NVIDIA tooling is not required.' if WINDOWS else
            'On AMD GPUs try rocm-smi; NVIDIA tooling is not required.')})
    if command in COMMANDS:
        return _execute(COMMANDS[command], process_session.number(args, 'timeout', 10, 1, 1800), args)
    shell = args.get('shell', 'auto')
    report = _launch(shell_argv(command, shell), timeout, args)
    report = retry_in_bash(command, shell, report, lambda argv: _launch(argv, timeout, args))
    return process_session.encode_report(process_session.pipe_warning(command, report))


def retry_in_bash(command, shell, report, launch):
    """Nothing ran: PowerShell refused the text while parsing. Bash syntax (&&, export)
    is the usual cause, so run it in the shell it was written for and say so."""
    if shell != 'auto' or os.name != 'nt' or not _powershell_could_not_parse(report) or not git_bash():
        return report
    retried = launch(shell_argv(command, 'bash'))
    retried['shell_retry'] = ('Windows PowerShell could not parse this command (nothing ran), so it ran in '
                              'Git Bash instead. Use shell="bash" for bash syntax.')
    return retried
