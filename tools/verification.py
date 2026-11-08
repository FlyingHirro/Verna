"""Filesystem evidence used by autonomous completion; never inferred from narration."""
import hashlib
import os
from pathlib import Path


def _sha256(path):
    with open(path, 'rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def _snapshot(root, cache=None):
    root = Path(root).resolve()
    if cache is None:
        return python_snapshot(root)
    if root not in cache:
        cache[root] = python_snapshot(root)
    return cache[root]


def python_snapshot(root):
    root = Path(root).resolve()
    files = {}
    for folder, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if not d.startswith('.') and d not in
                   {'__pycache__', 'node_modules', 'outputs', 'before'}
                   and not Path(folder, d).is_symlink()]
        for name in names:
            path = Path(folder, name)
            if path.suffix == '.py' and not path.is_symlink():
                files[str(path.resolve())] = _sha256(path)
    return files


class VerificationState:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.baseline = python_snapshot(self.root)
        self.watched = set()
        self.extra_roots = set()
        self.receipt = None

    def watch(self, path):
        """Track explicit mutation targets outside cwd before a tool runs."""
        path = Path(path).resolve()
        if path.is_relative_to(self.root):
            relative_dirs = path.relative_to(self.root).parts[:-1] if not path.is_dir() else path.relative_to(self.root).parts
            if not any(part.startswith('.') or part in {'__pycache__', 'node_modules', 'outputs', 'before'}
                       for part in relative_dirs):
                return
        if path.is_dir():
            if path not in self.extra_roots:
                for name, digest in python_snapshot(path).items():
                    if name not in self.watched:
                        self.baseline.setdefault(name, digest)
                self.extra_roots.add(path)
        elif path.suffix == '.py' and str(path) not in self.watched:
            self.watched.add(str(path))
            if path.exists() and not any(path.is_relative_to(root) for root in self.extra_roots):
                self.baseline.setdefault(str(path), _sha256(path))

    def current(self, snapshot_cache=None):
        current = dict(_snapshot(self.root, snapshot_cache))
        for root in self.extra_roots:
            current.update(_snapshot(root, snapshot_cache))
        for name in self.watched:
            path = Path(name)
            if path.exists():
                current[name] = _sha256(path)
        return current

    def changed(self, current=None):
        if current is None:
            current = self.current()
        return {p for p in self.baseline.keys() | current.keys()
                if self.baseline.get(p) != current.get(p)}

    def completion_error(self):
        # Share one fresh snapshot per directory for this attempt only. A later
        # completion attempt must still reread the code, including same-size edits.
        snapshots = {}
        current = self.current(snapshots)
        changed = self.changed(current)
        if not changed and self.receipt is None:
            return None
        receipt = self.receipt or {}
        if not receipt:
            return 'Run real tests with run_tests; require at least one test and no failures/errors/skips.'
        if not receipt.get('passed') or receipt.get('tests_run', 0) < 1:
            counts = ', '.join(f'{key}={receipt.get(key, 0)}' for key in
                               ('tests_run', 'failures', 'errors', 'skipped', 'timed_out', 'source_changed'))
            return ('Verification did not pass (' + counts + '). Inspect the results, fix the cause '
                    'and rerun run_tests, or finish with status incomplete.')
        snapshot = receipt.get('snapshot', {})
        if any(p not in snapshot or snapshot[p] != current.get(p) for p in changed if p in current):
            return 'Python files changed after verification or were outside its scope. Run run_tests again covering the changed project.'
        # A deletion must also be within the verified project and remain deleted.
        project = Path(receipt['project'])
        if any(not Path(p).is_relative_to(project) for p in changed):
            return 'Verification must cover the changed project.'
        if snapshot != _snapshot(project, snapshots):
            return 'Source or tests changed after verification. Run run_tests again.'
        untested = [p for p in changed if p in current and p not in receipt.get('tested_files', [])]
        if untested:
            return ('Tests did not call Python functions in changed files: ' +
                    ', '.join(str(Path(p).relative_to(project)) for p in sorted(untested)) +
                    '. Add tests of the actual implementation and rerun run_tests.')
        return None
