"""
tools/run_command.py

Runs a small set of PRE-APPROVED commands by name. Deliberately does NOT let
the model pass arbitrary shell strings — voice-controlled arbitrary shell
execution is a bad idea (a misheard transcription becomes a shell command).

Add new commands to COMMANDS below. Each entry is the exact command line
that gets executed — the model can only pick the key, never the command text.
"""

import subprocess
import sys
import tempfile
import re
import os
import shutil
from tools.execution_control import wait_process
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

SCHEMA = {
    "type": "function",
    "function": {
        "name": "run_command",
        "description": (
            "Run a pre-approved system command and return its output. "
            f"Available commands: {', '.join(COMMANDS.keys())}, pip_install. "
            "This does NOT accept arbitrary shell text. pip_install installs package names only."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "enum": [*COMMANDS.keys(), "pip_install"],
                    "description": "Which pre-approved command to run",
                },
                "packages": {
                    "type": "string",
                    "description": "Space-separated PyPI package specs, required for pip_install (example: google-api-python-client google-auth-oauthlib).",
                },
            },
            "required": ["command"],
        },
    },
}


def _execute(argv, timeout):
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(argv, stdout=out, stderr=err,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        timed_out = wait_process(proc, timeout)
        out.seek(0)
        err.seek(0)
        stdout, stderr = out.read(MAX_OUTPUT_BYTES + 1), err.read(MAX_OUTPUT_BYTES + 1)
    return result({'exit_code': proc.returncode, 'timed_out': timed_out,
                   'stdout': stdout[:1500].decode('utf-8', 'replace'),
                   'stderr': stderr[:1500].decode('utf-8', 'replace'),
                   'truncated': len(stdout) > 1500 or len(stderr) > 1500})


def run(args: dict) -> str:
    command = str(args.get('command', '')).strip()
    if command == 'pip_install':
        packages = str(args.get('packages', '')).split()
        if not packages:
            return 'Error: pip_install requires package names.'
        if any(not _PACKAGE_SPEC.fullmatch(package) for package in packages):
            return 'Error: invalid package spec; pass names/version constraints only, no pip options.'
        return _execute([sys.executable, '-m', 'pip', 'install', *packages], 300)
    if command not in COMMANDS:
        return f"Error: '{command}' is not an approved command."
    if command == 'gpu_status' and shutil.which('nvidia-smi') is None:
        return result({'status':'incomplete', 'error':'nvidia-smi is unavailable on this system. Use gpu_stats for Windows GPU counters; NVIDIA tooling is not required.'})
    return _execute(COMMANDS[command], 10)
