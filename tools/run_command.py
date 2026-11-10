"""Confirmed shell/argv execution with turn-owned sessions and bounded output."""
import sys
import re
import os
import shutil
from pathlib import Path
from tools import process_session
from tools.toolkit_support import result

MAX_OUTPUT_BYTES = 64_000

COMMANDS = {
    "list_processes": ["tasklist"],
    "disk_space": ["wmic", "logicaldisk", "get", "size,freespace,caption"],
    "ip_config": ["ipconfig"],
    "system_uptime": ["net", "stats", "srv"],
    "gpu_status": ["nvidia-smi"],  # harmless no-op message on AMD systems without it
}

# pip install accepts package specs here, not arbitrary pip options/commands.
_PACKAGE_SPEC = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(?:\[[A-Za-z0-9_,.-]+\])?(?:[<>=!~]+[A-Za-z0-9.*+_-]+)?$")

EXECUTION_PROPERTIES = {
    'tty': {'type': 'boolean', 'description': 'Use a real Windows ConPTY terminal. stdout is merged UTF-8 VT output; stderr is included there. Default false (pipes).'},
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
            "Use cwd for the working directory. Set yield_time_ms to return early with a session_id; "
            "then use process_session to poll/send stdin/terminate. Omit yield_time_ms to wait for completion. "
            "Check running, exit_code and timed_out. Output pages include offsets for recovery. "
            f"Legacy presets remain available: {', '.join(COMMANDS.keys())}, pip_install."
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
                "shell": {"type":"string", "enum":["auto", "powershell", "pwsh", "cmd", "bash", "sh"]},
                "cwd": {"type":"string", "description":"Working directory; defaults to the active project."},
                "env": {"type":"object", "additionalProperties":{"type":"string"},
                        "description":"Environment overrides; inherited environment is preserved."},
                "timeout": {"type":"number", "minimum":1, "maximum":1800},
                "yield_time_ms": {"type":"integer", "minimum":0, "maximum":10000},
                "max_output_chars": {"type":"integer", "minimum":256, "maximum":64000, "default":32000},
                "expected_exit_codes": {"type":"array", "items":{"type":"integer"}, "minItems":1, "maxItems":32,
                                        "description":"Exit codes to treat as success; default [0]. For grep no-match use [0,1]."},
            },
            "required": [],
        },
    },
}


def shell_argv(command, shell='auto'):
    if shell == 'auto':
        shell = 'powershell' if os.name == 'nt' else 'sh'
    if shell in {'powershell', 'pwsh'}:
        binary = 'powershell.exe' if shell == 'powershell' else 'pwsh'
        encoding = '[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new(); $OutputEncoding = [Console]::OutputEncoding; '
        return [binary, '-NoProfile', '-NonInteractive', '-Command', encoding + command]
    if shell == 'cmd':
        if os.name != 'nt':
            raise ValueError('cmd is available only on Windows')
        return [os.environ.get('COMSPEC', 'cmd.exe'), '/d', '/s', '/c', command]
    if shell in {'sh', 'bash'}:
        binary = shutil.which(shell)
        if binary is None:
            raise ValueError(f'{shell} is not installed')
        return [binary, '-c', command]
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


def _execute(argv, timeout, args=None):
    args = args or {}
    cwd, env = execution_options(args)
    return process_session.encode_report(process_session.launch(argv, cwd, env, timeout, args))


def run(args: dict) -> str:
    command = args.get('command', '')
    argv = args.get('argv')
    if not isinstance(command, str):
        raise ValueError('command must be text')
    command = command.strip()
    if command and argv is not None:
        raise ValueError('Supply exactly one of command or argv')
    timeout = process_session.number(args, 'timeout', 30, 1, 1800)
    if argv is not None:
        if not isinstance(argv, list) or not argv or any(not isinstance(a, str) or '\0' in a for a in argv) or not argv[0]:
            raise ValueError('argv must be a nonempty array of strings without NUL characters')
        return _execute(argv, timeout, args)
    if not command or len(command) > 100000 or '\0' in command:
        raise ValueError('command is required (maximum 100000 characters, no NUL)')
    if command == 'pip_install':
        packages = str(args.get('packages', '')).split()
        if not packages:
            return 'Error: pip_install requires package names.'
        if any(not _PACKAGE_SPEC.fullmatch(package) for package in packages):
            return 'Error: invalid package spec; pass names/version constraints only, no pip options.'
        return _execute([sys.executable, '-m', 'pip', 'install', *packages],
                        process_session.number(args, 'timeout', 300, 1, 1800), args)
    if command == 'gpu_status' and shutil.which('nvidia-smi') is None:
        return result({'status':'incomplete', 'error':'nvidia-smi is unavailable on this system. Use gpu_stats for Windows GPU counters; NVIDIA tooling is not required.'})
    if command in COMMANDS:
        return _execute(COMMANDS[command], process_session.number(args, 'timeout', 10, 1, 1800), args)
    return _execute(shell_argv(command, args.get('shell', 'auto')), timeout, args)
