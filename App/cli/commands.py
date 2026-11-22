"""CLI commands. dispatch/ReplContext/CommandResult are added in a later step."""
import os
import re
import subprocess
from typing import NamedTuple

_MENTION = re.compile(r'(?<!\S)@(\S+)')
_TRAIL = '.,;:!?)]}\'"'


class ShellResult(NamedTuple):
    output: str
    code: int


def parse_mentions(text: str, folder: str):
    """Pull `@path/to/file` mentions that resolve to existing files out of text."""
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

    def sub(m):
        found = resolve(m.group(1))
        if not found:
            return m.group(0)
        path, tail = found
        if path not in files:
            files.append(path)
        return tail

    new = _MENTION.sub(sub, text)
    if files:
        new = re.sub(r'[ \t]{2,}', ' ', new).strip()
    return new, files


def run_shell(cmd: str, folder: str) -> ShellResult:
    try:
        p = subprocess.run(cmd, shell=True, cwd=folder, capture_output=True, text=True,
                           encoding='utf-8', errors='replace', timeout=600)
    except subprocess.TimeoutExpired:
        return ShellResult('Command timed out after 600 seconds.', 124)
    return ShellResult((p.stdout or '') + (p.stderr or ''), p.returncode)
