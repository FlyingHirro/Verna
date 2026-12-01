"""One-shot checks after file edits: report only the errors an edit introduced.

Ruff for Python (syntax errors and undefined names in milliseconds; pyright when Ruff
is missing), ``node --check`` for JavaScript and a JSON parse. A missing,
failing or slow checker never fails the edit; it reports ``unavailable`` or
``timeout`` instead. Errors are compared by (rule, message), ignoring line numbers,
against a baseline taken before the edit, so pre-existing errors are only counted.
"""
import collections
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time

from tools import execution_control as execution, tool_result
from tools.owned_process import owned_process

TIMEOUT = 15.0
MAX_NEW = 10
_CHECKERS = {'.py': 'python', '.js': 'node', '.mjs': 'node', '.cjs': 'node', '.json': 'json'}
# Errors that are bugs in any codebase: syntax, undefined names, invalid comparisons.
_RUFF_RULES = 'E9,F63,F7,F82'


def checker_for(path):
    return _CHECKERS.get(Path(path).suffix.lower())


def _ruff_path():
    return shutil.which('ruff', path=str(Path(sys.executable).parent)) or shutil.which('ruff')


def _ruff(path, timeout):
    exe = _ruff_path()
    if not exe:
        return None
    done = _run([exe, 'check', '--no-cache', '--isolated', '--output-format', 'json', '--select', _RUFF_RULES,
                 str(path)], path, timeout)
    return [{'line': (item.get('location') or {}).get('row', 1), 'rule': item.get('code') or 'syntax',
             'message': item.get('message', '')} for item in json.loads(done.stdout or '[]')]


def _python(path, timeout):
    """Ruff after every edit (fast); pyright only where Ruff is not installed."""
    errors = _ruff(path, timeout)
    return errors if errors is not None else _pyright(path, timeout)


def _pyright_path():
    return shutil.which('pyright', path=str(Path(sys.executable).parent)) or shutil.which('pyright')


_ROOT_MARKERS = ('pyrightconfig.json', 'pyproject.toml', '.git')


def project_root(path):
    """Nearest folder with a project marker, so imports of sibling packages resolve."""
    path = Path(path).absolute()
    for folder in path.parents:
        if any((folder / marker).exists() for marker in _ROOT_MARKERS):
            return folder
    return path.parent


def _run(argv, path, timeout, cwd=None):
    """Run a checker as an owned process tree: timeout or cancellation kills all of it."""
    deadline = time.monotonic() + timeout
    with owned_process(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8',
                       errors='replace', cwd=str(cwd or Path(path).parent)) as proc:
        while True:
            execution.check()
            left = deadline - time.monotonic()
            if left <= 0:
                raise subprocess.TimeoutExpired(argv, timeout)
            try:
                stdout, stderr = proc.communicate(timeout=min(.2, left))
                return subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)
            except subprocess.TimeoutExpired:
                continue


def _pyright(path, timeout):
    exe = _pyright_path()
    if not exe:
        return None
    output = json.loads(_run([exe, '--outputjson', str(path)], path, timeout, project_root(path)).stdout)
    return [{'line': item['range']['start']['line'] + 1, 'rule': item.get('rule') or 'error',
             'message': item.get('message', '')}
            for item in output.get('generalDiagnostics', []) if item.get('severity') == 'error']


def _node(path, timeout):
    exe = shutil.which('node')
    if not exe:
        return None
    done = _run([exe, '--check', str(path)], path, timeout)
    if done.returncode == 0:
        return []
    stderr = done.stderr or ''
    match = re.search(re.escape(str(path)) + r':(\d+)', stderr)
    message = next((line.strip() for line in stderr.splitlines() if line.strip().startswith('SyntaxError')),
                   stderr.strip().splitlines()[0] if stderr.strip() else 'node --check failed')
    return [{'line': int(match.group(1)) if match else 1, 'rule': 'SyntaxError', 'message': message}]


def _json(path, timeout):
    try:
        json.loads(path.read_text(encoding='utf-8-sig'))
    except json.JSONDecodeError as exc:
        return [{'line': exc.lineno, 'rule': 'JSONDecodeError', 'message': exc.msg}]
    return []


def run_check(path, timeout=TIMEOUT):
    """{'checker', 'status': ok|unavailable|timeout, 'errors': [...]}; never raises."""
    path = Path(path).absolute()
    checker = checker_for(path)
    try:
        errors = {'python': _python, 'pyright': _pyright, 'node': _node, 'json': _json}[checker](path, timeout)
    except subprocess.TimeoutExpired:
        return {'checker': checker, 'status': 'timeout', 'errors': []}
    except Exception:  # Unparsable output, missing file, unknown type: no check ran.
        errors = None
    if errors is None:
        return {'checker': checker, 'status': 'unavailable', 'errors': []}
    return {'checker': checker, 'status': 'ok', 'errors': errors}


def compare(checker, baseline, after):
    """The ``diagnostics`` payload: errors in ``after`` that the baseline did not have."""
    if after.get('status') != 'ok':
        return {'checker': checker, 'status': after.get('status', 'unavailable'), 'new': [],
                'preexisting_count': 0}
    remaining = collections.Counter((e['rule'], e['message']) for e in baseline)
    new, preexisting = [], 0
    for error in after['errors']:
        key = (error['rule'], error['message'])
        if remaining[key] > 0:
            remaining[key] -= 1
            preexisting += 1
        else:
            new.append(error)
    return {'checker': checker, 'status': 'new_errors' if new else 'clean', 'new': new[:MAX_NEW],
            'preexisting_count': preexisting}


def _target(name, args):
    """The checkable file a successful call would change, or None."""
    if not isinstance(args, dict) or not isinstance(args.get('path'), str):
        return None
    if name == 'file_ops':
        if args.get('action') not in {'write', 'append', 'edit'} or args.get('dry_run'):
            return None
    elif name != 'write_file':
        return None
    path = Path(args['path']).expanduser().absolute()
    return path if checker_for(path) else None


def _sha256(path):
    with open(path, 'rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


@contextlib.contextmanager
def track(name, args, cache):
    """Yield ``attach(result)``: adds ``diagnostics`` to a successful edit's result.

    Any failure inside the check leaves the tool result exactly as returned.
    """
    path = baseline = None
    try:
        path = _target(name, args)
        if path is not None:
            if not path.is_file():
                baseline = []
            else:
                digest = _sha256(path)
                baseline = cache.get(path, digest)
                if baseline is None:
                    report = run_check(path)
                    if report['status'] == 'ok':
                        baseline = report['errors']
                        cache.put(path, digest, baseline)
                    # else: baseline unknown (None) -- pre-existing errors must not look new.
    except Exception:
        path = None

    def succeeded(result):
        if name == 'write_file':  # legacy text results; refusals are plain strings too
            return isinstance(result, str) and result.startswith('Arquivo salvo em')
        return tool_result.normalize(result)['status'] == 'ok'

    def attach(result):
        if path is None:
            return result
        try:
            if not succeeded(result):
                return result
            after = run_check(path)
            if after['status'] == 'ok':
                cache.put(path, _sha256(path), after['errors'])
            checker = after['checker'] or checker_for(path)
            if baseline is None and after['status'] == 'ok':
                diagnostics = {'checker': checker, 'status': 'unavailable', 'new': [], 'preexisting_count': 0}
            else:
                diagnostics = compare(checker, baseline, after)
            report = tool_result.normalize(result)
            data = report['data']
            if isinstance(data, str) and data == result:
                # Legacy text results stay byte-identical at the start.
                return result + '\n[diagnostics] ' + json.dumps(diagnostics, ensure_ascii=False)
            report['data'] = ({**data, 'diagnostics': diagnostics} if isinstance(data, dict)
                              else {'output': data, 'diagnostics': diagnostics})
            return tool_result.dumps(report)
        except Exception:
            return result

    yield attach


class BaselineCache:
    """Errors per (file, content hash), so repeated edits need one check each."""

    def __init__(self, limit=256):
        self.limit = limit
        self._items = collections.OrderedDict()
        self._lock = threading.Lock()  # parallel tool calls share one cache

    @staticmethod
    def _key(path, sha256):
        return os.path.normcase(str(Path(path).resolve())), sha256

    def get(self, path, sha256):
        with self._lock:
            return self._items.get(self._key(path, sha256))

    def put(self, path, sha256, errors):
        key = self._key(path, sha256)
        with self._lock:
            self._items[key] = list(errors)
            self._items.move_to_end(key)
            while len(self._items) > self.limit:
                self._items.popitem(last=False)
