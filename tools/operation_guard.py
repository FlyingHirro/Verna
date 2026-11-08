"""In-process operation leases and optimistic checks for shared agent files."""
import copy
import hashlib
import os
import threading
import uuid
import re
from contextlib import contextmanager
from pathlib import Path
from tools import execution_control

_lock = threading.RLock()
_leases = {}
MUTATIONS = {'write', 'append', 'edit', 'move', 'rename', 'delete', 'mkdir'}
PATH_KEYS = ('path', 'destination', 'cwd', 'reference_path', 'salvar_em', 'arquivo_referencia', 'project', 'pasta', 'blend_file', 'output_path', 'blender_path')
GENERATED_DIR = Path(__file__).resolve().parent / 'generated'


class FileConflict(RuntimeError):
    pass


def prepare(name, args):
    args = copy.deepcopy(args)
    if name in {'execute_code', 'run_tests'}:
        args.setdefault('cwd' if name == 'execute_code' else 'project', os.getcwd())
    for key in PATH_KEYS:
        if isinstance(args.get(key), str) and args[key].strip():
            value = os.path.expanduser(args[key])
            if name == 'file_search' and key == 'pasta' and not os.path.isabs(value):
                from tools.file_search import RAIZ_PADRAO
                value = os.path.join(RAIZ_PADRAO, value)
            args[key] = os.path.abspath(value)
    return args


def resources(name, args):
    write = (name == 'write_file' or name == 'file_ops' and args.get('action') in MUTATIONS)
    if name == 'create_tool' and re.fullmatch(r'[a-z][a-z0-9_]*', str(args.get('name', ''))):
        target = os.path.normcase(os.path.realpath(GENERATED_DIR / (args['name'] + '.py')))
        return [('*', True), (target, True)]
    # Arbitrary code and tools without declared effects require exclusive access.
    if name in {'execute_code', 'run_tests', 'create_tool', 'run_command', 'download_file', 'download_via_click', 'create_chart', 'take_screenshot'}:
        return [('*', True)]
    from tools.registry import _TOOLS_REQUEREM_CONFIRMACAO
    if name in _TOOLS_REQUEREM_CONFIRMACAO:
        paths = [(os.path.normcase(os.path.realpath(args[key])), key != 'blender_path')
                 for key in ('blend_file', 'output_path', 'blender_path') if isinstance(args.get(key), str) and args[key]]
        return [('*', True), *paths]
    if name == 'file_search':
        from tools.file_search import _raiz_segura
        root = _raiz_segura(args.get('pasta'))
        return [(os.path.normcase(root), False)] if root else []
    if name in {'file_ops', 'read_file', 'list_files', 'write_file', 'read_pdf', 'analyze_image', 'analyze_video', 'compare_field_across_files'}:
        return [(os.path.normcase(os.path.realpath(args[k])), write if k in {'path', 'destination'} else False)
                for k in PATH_KEYS if args.get(k)]
    if name == 'browser':
        return [('browser:' + str(args.get('session', 'new')), True)] + (
            [(os.path.normcase(os.path.realpath(args['path'])), True)] if args.get('path') else [])
    return []


def _overlap(a, b):
    if '*' in (a, b) or a == b:
        return True
    if a.startswith('browser:') or b.startswith('browser:'):
        return False
    try:
        return os.path.commonpath([a, b]) in (a, b)
    except ValueError:
        return False


def stamp(filename):
    try:
        path = Path(filename)
        stat = path.stat()
        digest = None
        # A bounded read tool must not hash a multi-gigabyte attachment first.
        if path.is_file() and stat.st_size <= 10_000_000:
            with path.open('rb') as source:
                digest = hashlib.sha256(source.read(10_000_001)).hexdigest()
        return stat.st_ino, stat.st_size, stat.st_mtime_ns, digest
    except FileNotFoundError:
        return None


@contextmanager
def guard(name, args, observed):
    execution_control.check()
    targets = resources(name, args)
    token = uuid.uuid4().hex
    before = {p: stamp(p) for p, _ in targets if p != '*' and not p.startswith('browser:')}
    def verify():
        execution_control.check()
        if resources(name, args) != targets or any(stamp(p) != value for p, value in before.items()):
            raise FileConflict('Operation target changed while awaiting approval; inspect it and retry.')
    with _lock:
        if any((write or other_write) and _overlap(path, other_path)
               for path, write in targets for group in _leases.values() for other_path, other_write in group):
            raise FileConflict('Another agent is using this resource; wait, reread it and retry.')
        for path, write in targets:
            if write and path in observed and observed[path] != before.get(path):
                raise FileConflict('File changed since this agent read it; reread before editing.')
        _leases[token] = targets
    succeeded = False
    try:
        yield verify
        succeeded = True
    finally:
        with _lock:
            try:
                if succeeded:
                    for path, _ in targets:
                        if path in before:
                            observed[path] = stamp(path)
            finally:
                _leases.pop(token, None)
