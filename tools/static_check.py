"""Static analysis receipt: ruff when installed, ast otherwise. Never runs the project."""
import ast
import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

from tools import tool_result
from tools.toolkit_support import prop, result, schema

MAX_PROJECT_FILES = 400
MAX_ISSUES_REPORTED = 30
MAX_ISSUE_CHARS = 300
TIMEOUT = 120
SKIP_DIRS = frozenset({'.git', 'node_modules', '.venv', 'venv', '__pycache__', '.mypy_cache',
                       '.ruff_cache', '.tox', 'build', 'dist', '.pytest_cache'})
_RECEIPTS = {}


def _digest(path):
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _python_files(root):
    files = []
    for base, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in names:
            if name.endswith('.py'):
                files.append(Path(base) / name)
    files.sort()
    return files[:MAX_PROJECT_FILES]


def _has_ruff():
    try:
        probe = subprocess.run([sys.executable, '-m', 'ruff', '--version'], capture_output=True,
                               timeout=15, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


def _run_ruff(root):
    proc = subprocess.run([sys.executable, '-m', 'ruff', 'check', '--output-format', 'json', str(root)],
                          capture_output=True, text=True, timeout=TIMEOUT, cwd=str(root),
                          encoding='utf-8', errors='replace', stdin=subprocess.DEVNULL)
    issues = []
    try:
        rows = json.loads(proc.stdout)
    except ValueError:
        rows = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        code = str(row.get('code') or '')
        issues.append({'path': str(row.get('path') or ''), 'line': (row.get('location') or {}).get('row'),
                       'code': code, 'message': str(row.get('message') or '')[:MAX_ISSUE_CHARS],
                       'severity': 'error' if code.startswith(('E9', 'F')) else 'warning'})
    errors = [item for item in issues if item['severity'] == 'error']
    return proc.returncode == 0 and not errors, issues[:MAX_ISSUES_REPORTED], len(issues)


def _run_ast(root, files):
    issues = []
    for path in files:
        try:
            ast.parse(path.read_text(encoding='utf-8-sig'))
        except (SyntaxError, UnicodeDecodeError, OSError, ValueError) as exc:
            issues.append({'path': str(path), 'line': getattr(exc, 'lineno', None), 'code': 'syntax',
                           'message': str(exc)[:MAX_ISSUE_CHARS], 'severity': 'error'})
    return not issues, issues[:MAX_ISSUES_REPORTED], len(issues)


SCHEMA = schema('static_check', 'Analyze a project folder statically (ruff if installed, ast otherwise): syntax and lint problems without executing any project code. Returns receipt_id; the evidence ledger counts it as a check covering freshly unchanged files in that project.', {'project': prop(description='Folder to analyze'), 'mode': prop(description='auto (default), ruff or ast')}, ['project'])


def run(args):
    root = Path(str(args.get('project') or '.')).absolute()
    if not root.is_dir():
        return tool_result.dumps('static_check: the project folder does not exist.', 'error')
    mode = str(args.get('mode') or 'auto')
    files = _python_files(root)
    if mode == 'ruff' or (mode == 'auto' and _has_ruff()):
        analyzer = 'ruff'
        clean, listed, total = _run_ruff(root)
    elif mode in {'auto', 'ast'}:
        analyzer = 'ast'
        clean, listed, total = _run_ast(root, files)
    else:
        return tool_result.dumps('static_check: mode must be auto, ruff or ast.', 'error')
    receipt_id = uuid.uuid4().hex
    receipt = {'receipt_id': receipt_id, 'project': str(root), 'mode': analyzer, 'passed': clean,
               'issues': total, 'errors': listed, 'snapshot': {str(p): _digest(p) for p in files},
               'created': time.time()}
    if len(_RECEIPTS) >= 32:
        _RECEIPTS.pop(next(iter(_RECEIPTS)))
    _RECEIPTS[receipt_id] = receipt
    return result({'passed': clean, 'mode': analyzer, 'issues': total, 'errors': listed,
                   'files_checked': len(files), 'receipt_id': receipt_id})


def take_receipt(receipt_id):
    """The stored receipt for one static_check run, or None."""
    return _RECEIPTS.get(receipt_id)
