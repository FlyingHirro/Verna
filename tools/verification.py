"""Filesystem evidence used by autonomous completion; never inferred from narration."""
import hashlib
import os
import collections
from pathlib import Path

SOURCE_EXTENSIONS = {'.py', '.js', '.mjs', '.cjs', '.jsx', '.ts', '.tsx', '.html', '.css',
                     '.go', '.rs', '.java', '.kt', '.kts', '.cs', '.fs', '.vb', '.rb', '.php', '.swift',
                     '.c', '.cc', '.cpp', '.h', '.hpp', '.scala', '.gradle', '.csproj', '.mod', '.vue', '.svelte',
                     '.json', '.yaml', '.yml', '.toml', '.ini', '.cfg', '.md', '.txt', '.sql', '.ps1', '.sh'}
TEST_REQUIRED_EXTENSIONS = SOURCE_EXTENSIONS - {'.md', '.txt'}
ARTIFACT_EXTENSIONS = {'.png','.jpg','.jpeg','.webp','.pdf','.glb','.obj','.csv','.xlsx','.docx','.pptx'}


SKIPPED_DIRS = {'__pycache__', 'node_modules', 'outputs', 'before', 'site-packages'}
# Folders that mark themselves as environments or caches (a virtualenv's
# pyvenv.cfg, cargo's CACHEDIR.TAG), whatever they are called.
_SKIP_MARKERS = ('pyvenv.cfg', 'CACHEDIR.TAG')
# Large artifacts (datasets, PDFs, models) are re-hashed only when their size,
# modification time or file identity changes; source files are always re-read.
_LARGE_FILE = 1024 * 1024
_large_digests = {}


def _sha256(path):
    stat = os.stat(path)
    key = None
    if stat.st_size >= _LARGE_FILE and Path(path).suffix.lower() in ARTIFACT_EXTENSIONS:
        key = (os.path.normcase(str(path)), stat.st_size, stat.st_mtime_ns, stat.st_ino)
        if key in _large_digests:
            return _large_digests[key]
    with open(path, 'rb') as source:
        digest = hashlib.file_digest(source, 'sha256').hexdigest()
    if key is not None:
        if len(_large_digests) > 4096:
            _large_digests.clear()
        _large_digests[key] = digest
    return digest


def _skip_dir(folder, name):
    if name.startswith('.') or name in SKIPPED_DIRS:
        return True
    path = Path(folder, name)
    if path.is_symlink():
        return True
    return any((path / marker).is_file() for marker in _SKIP_MARKERS)


def _snapshot(root, cache=None):
    root = Path(root).resolve()
    if cache is None:
        return python_snapshot(root)
    if root not in cache:
        cache[root] = python_snapshot(root)
    return cache[root]


def project_snapshot(root):
    root = Path(root).resolve()
    files = {}
    for folder, dirs, names in os.walk(root, followlinks=False):
        # Virtualenvs, package and build caches are not the user's work and
        # made the first edit (and every run_tests) hash thousands of files.
        dirs[:] = [d for d in dirs if not _skip_dir(folder, d)]
        for name in names:
            path = Path(folder, name)
            if path.suffix.lower() in SOURCE_EXTENSIONS | ARTIFACT_EXTENSIONS and not path.is_symlink():
                files[str(path.resolve())] = _sha256(path)
    return files


# Compatibility for callers of the original Python-only scanner.
python_snapshot = project_snapshot


class VerificationState:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.baseline = python_snapshot(self.root)
        self.watched = set()
        self.required_outputs = set()
        self.extra_roots = set()
        self._receipt = None
        self._receipts = collections.OrderedDict()
        self.artifact_receipts = {}
        self.failed_assertions = {}
        self.static_receipts = collections.OrderedDict()

    @property
    def receipt(self):return self._receipt

    @receipt.setter
    def receipt(self, value):
        self._receipt = value
        if value is None:
            return
        else:
            key = (value.get('project'), value.get('runner', 'python'), value.get('scope', 'measured'))
            self._receipts[key] = value
            self._receipts.move_to_end(key)
            while len(self._receipts)>16:self._receipts.popitem(last=False)

    def watch(self, path):
        """Track explicit mutation targets outside cwd before a tool runs."""
        path = Path(path).resolve()
        if path.is_relative_to(self.root):
            relative_dirs = path.relative_to(self.root).parts[:-1] if not path.is_dir() else path.relative_to(self.root).parts
            if not any(part.startswith('.') or part in SKIPPED_DIRS
                       for part in relative_dirs) and path.suffix.lower() in SOURCE_EXTENSIONS | ARTIFACT_EXTENSIONS:
                return
        if path.is_dir():
            if path not in self.extra_roots:
                for name, digest in python_snapshot(path).items():
                    if name not in self.watched:
                        self.baseline.setdefault(name, digest)
                self.extra_roots.add(path)
        elif str(path) not in self.watched:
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

    def output(self, path):
        """A tool-reported output also needs verification when its name was generated."""
        path=Path(path).resolve()
        if path.is_file():
            self.watched.add(str(path))
            self.baseline.setdefault(str(path),None)

    def changed(self, current=None):
        if current is None:
            current = self.current()
        return {p for p in self.baseline.keys() | current.keys()
                if self.baseline.get(p) != current.get(p)}

    def completion_error(self, current=None, snapshots=None):
        return self.assess(current, snapshots)['error']

    def assess(self, current=None, snapshots=None):
        """One fresh assessment for the completion gate and all evidence displays."""
        snapshots = {} if snapshots is None else snapshots
        if current is None:
            current = self.current(snapshots)
        changed = self.changed(current)
        required = changed | self.required_outputs
        missing = self.required_outputs - current.keys()
        code = {p for p in required if Path(p).suffix.lower() in TEST_REQUIRED_EXTENSIONS}
        source = code.intersection(current)
        artifacts = required - source
        covered, checks, evidence = set(), [], []
        for path, item in self.artifact_receipts.items():
            fresh = bool(item.get('passed')) and item.get('sha256') == current.get(path)
            checks.append({'kind': 'artifact', 'path': path, 'passed': bool(item.get('passed')), 'current': fresh})
            if fresh and path in artifacts and path not in missing:
                covered.add(path)
                evidence.append({'kind': 'artifact', 'path': path, 'sha256': current.get(path)})

        for failure in self.failed_assertions.values():
            checks.append({'kind': 'artifact', 'passed': False, 'current': False, **failure})
            covered.discard(failure['path'])

        projects = []
        test_error = None
        stale = False
        for item in self._receipts.values():
            project = Path(item['project']).resolve()
            projects.append(project)
            snapshot = item.get('snapshot') or {}
            fresh = _sources(snapshot) == _sources(_snapshot(project, snapshots))
            count = item.get('tests_run')
            passed = bool(item.get('passed')) and (count > 0 if count is not None else bool(item.get('execution_confirmed')))
            scope = item.get('scope', 'measured')
            checks.append({'kind': 'tests', 'project': str(project), 'runner': item.get('runner', 'python'),
                           'passed': passed, 'tests_run': item.get('tests_run'), 'current': fresh,
                           'scope': scope})
            if not passed:
                test_error = 'Verification did not pass. Inspect failures or missing execution evidence and rerun run_tests.'
                continue
            if not fresh:
                stale = True
                continue
            if scope == 'suite':
                candidates = {p for p in source if Path(p).suffix.lower() in suite_extensions(item['runner'])}
            else:
                candidates = source.intersection(item.get('tested_files', []))
            for path in sorted(candidates - covered):
                if Path(path).is_relative_to(project) and snapshot.get(path) == current[path]:
                    covered.add(path)
                    evidence.append({'kind': 'tests', 'path': path, 'sha256': current[path],
                                     'scope': scope})

        for item in self.static_receipts.values():
            project = Path(item['project']).resolve()
            fresh = item.get('snapshot', {}) == {p: v for p, v in _snapshot(project, snapshots).items()
                                                 if p.endswith('.py')}
            checks.append({'kind': 'static', 'project': str(project), 'mode': item.get('mode'),
                           'passed': bool(item.get('passed')), 'current': fresh, 'issues': item.get('issues', 0)})
            if item.get('passed') and fresh:
                evidence.append({'kind': 'static', 'project': str(project), 'mode': item.get('mode')})

        if stale and source - covered and not test_error:
            test_error = 'Source or tests changed after verification. Run run_tests again.'
        error = test_error
        if self.failed_assertions:
            failed_paths = {failure['path'] for failure in self.failed_assertions.values()}
            covered.difference_update(failed_paths)
            evidence = [item for item in evidence if item.get('path') not in failed_paths]
            failed = next(reversed(self.failed_assertions.values()))
            error = f"Failed artifact assertion on {failed['path']} ({failed['assertion']}). Repair and rerun that check."
        elif missing:
            error = 'Requested output is missing: ' + ', '.join(sorted(missing))
        elif artifacts - covered:
            path = min(artifacts - covered)
            error = ('Verify deletion with verify_artifact(exists=false): ' if path not in current else
                     'Verify produced artifacts with verify_artifact before completing: ') + path
        elif code and not projects:
            error = 'Run real tests with run_tests; require at least one test and no failures/errors/skips.'
        elif not error and any(not any(Path(p).is_relative_to(root) for root in projects) for p in code):
            error = 'Verification must cover the changed project.'
        elif not error and source - covered:
            error = ('Tests did not exercise or inspect changed files: ' + ', '.join(sorted(source - covered))
                     + '. Add tests of the actual implementation and rerun run_tests.')
        return {'error': error, 'checks': checks, 'evidence': evidence[:120], 'files_changed': sorted(changed),
                'uncovered': sorted(required - covered), 'missing_outputs': sorted(missing),
                'expected_outputs': sorted(self.required_outputs),
                'verified_outputs': sorted(self.required_outputs & covered)}


def suite_extensions(runner):
    # Suite success is evidence for that project's language, never measured coverage.
    program = runner.split()[0]
    if program in {'pytest', 'python'}:
        return {'.py'}
    if program in {'npm', 'pnpm', 'yarn', 'node', 'deno', 'bun', 'jest', 'vitest', 'mocha'}:
        return {'.js', '.jsx', '.ts', '.tsx', '.cjs', '.mjs', '.svelte', '.vue'}
    return {'go': {'.go'}, 'cargo': {'.rs'}, 'dotnet': {'.cs', '.fs', '.vb'},
            'mvn': {'.java'}, 'gradle': {'.java', '.kt'}, 'gradlew': {'.java', '.kt'}}.get(program, set())


def _sources(snapshot):
    return {p: v for p, v in snapshot.items() if Path(p).suffix.lower() in TEST_REQUIRED_EXTENSIONS}
