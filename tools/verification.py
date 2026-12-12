"""Filesystem evidence used by autonomous completion; never inferred from narration."""
import hashlib
import os
import collections
from pathlib import Path

SOURCE_EXTENSIONS = {'.py', '.js', '.mjs', '.cjs', '.jsx', '.ts', '.tsx', '.html', '.css',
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
    if stat.st_size >= _LARGE_FILE:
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
        self.extra_roots = set()
        self._receipt = None
        self._receipts = collections.OrderedDict()
        self.artifact_receipts = {}
        self.static_receipts = collections.OrderedDict()

    @property
    def receipt(self):return self._receipt

    @receipt.setter
    def receipt(self, value):
        self._receipt = value
        if value is None:self._receipts.clear()
        else:
            self._receipts[(value.get('project'),value.get('runner','python'))] = value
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
        # Share one fresh snapshot per directory for this attempt only. A later
        # completion attempt must still reread the code, including same-size edits.
        if snapshots is None:
            snapshots = {}
        if current is None:
            current = self.current(snapshots)
        changed = self.changed(current)
        for path in changed - current.keys():
            evidence=self.artifact_receipts.get(path) or {}
            if not evidence.get('passed') or evidence.get('sha256') is not None:
                return 'Verify deletion with verify_artifact(exists=false): ' + path
        artifacts = {p for p in changed if Path(p).suffix.lower() not in TEST_REQUIRED_EXTENSIONS}
        for path in artifacts:
            evidence = self.artifact_receipts.get(path) or {}
            if not evidence.get('passed') or evidence.get('sha256') != current.get(path):
                return 'Verify produced/deleted artifacts with verify_artifact before completing: ' + path
        changed -= artifacts
        if not changed and self.receipt is None:
            return None
        receipts = list(self._receipts.values())
        if not receipts:
            return 'Run real tests with run_tests; require at least one test and no failures/errors/skips.'
        covered=set();projects=[]
        for receipt in receipts:
            # tests_run is None when the runner's summary was not recognised: the receipt then
            # rests on the exit code (tools.test_receipts.receipt), so only a known 0 fails here.
            if not receipt.get('passed') or receipt.get('tests_run') == 0:
                return 'Verification did not pass. Inspect failures/errors/skips and rerun run_tests, or finish with status incomplete.'
            project=Path(receipt['project']);projects.append(project)
            snapshot=receipt.get('snapshot',{})
            # Reports/assets have their own byte-bound checks. Source and test
            # changes invalidate every earlier run for that project.
            source_only=lambda values:{p:v for p,v in values.items() if Path(p).suffix.lower() in TEST_REQUIRED_EXTENSIONS}
            if source_only(snapshot)!=source_only(_snapshot(project,snapshots)):
                return 'Source or tests changed after verification. Run run_tests again.'
            if receipt.get('universal'):
                # A project's own test command (pytest, npm test, cargo test...) covers every file
                # in the project that is unchanged since it ran; it cannot say which ones it exercised.
                covered.update(p for p in changed if Path(p).is_relative_to(project) and snapshot.get(p)==current.get(p))
            else:
                covered.update(p for p in receipt.get('tested_files',[]) if snapshot.get(p)==current.get(p))
        if any(not any(Path(p).is_relative_to(root) for root in projects) for p in changed):
            return 'Verification must cover the changed project.'
        untested = [p for p in changed if p in current and p not in covered]
        if untested:
            return ('Tests did not exercise or inspect changed files: ' +
                    ', '.join(sorted(untested)) +
                    '. Add tests of the actual implementation and rerun run_tests.')
        return None
