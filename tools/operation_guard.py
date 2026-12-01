"""In-process operation leases and optimistic checks for shared agent files."""
import copy
import hashlib
import os
import threading
import uuid
import contextvars
from contextlib import contextmanager
from pathlib import Path
from tools import execution_control

_lock = threading.RLock()
_leases = {}
_current_lease = contextvars.ContextVar('verna_operation_lease', default=None)
MUTATIONS = {'write', 'append', 'edit', 'move', 'rename', 'delete', 'mkdir'}
PATH_KEYS = ('path', 'destination', 'cwd', 'reference_path', 'salvar_em', 'arquivo_referencia', 'project', 'pasta', 'output_path')


class FileConflict(RuntimeError):
    pass


def prepare(name, args):
    args = copy.deepcopy(args)
    if name in {'execute_code', 'run_command', 'run_tests'}:
        args.setdefault('project' if name == 'run_tests' else 'cwd', os.getcwd())
    for key in PATH_KEYS:
        if isinstance(args.get(key), str) and args[key].strip():
            value = os.path.expanduser(args[key])
            args[key] = os.path.abspath(value)
    if name in {'run_command', 'execute_code'} and 'resources' in args:
        args['resources'] = {kind: [path for path, write in command_resources(args)
                                   if write == (kind == 'write')] for kind in ('read', 'write')}
    return args


def command_resources(args):
    """Declared cooperative effects; omitted scope conservatively locks all files.

    This is concurrency coordination, not enforcement of filesystem access.
    Resolve declarations against cwd just as the command resolves relative paths.
    """
    declared = args.get('resources')
    if declared is None:
        return [('*', True)]
    if not isinstance(declared, dict) or set(declared) - {'read', 'write'}:
        raise ValueError('resources must contain read/write path arrays.')
    targets = {}
    for kind in ('read', 'write'):
        paths = declared.get(kind, [])
        if not isinstance(paths, list) or len(paths) > 64:
            raise ValueError('resources read/write must be path arrays of at most 64 entries.')
        for path in paths:
            if not isinstance(path, str) or not path.strip() or '\0' in path or path == '*':
                raise ValueError('Resource paths must be nonempty filesystem paths, not wildcards.')
            if not os.path.isabs(path):
                path = os.path.join(args.get('cwd') or os.getcwd(), path)
            path = os.path.normcase(os.path.realpath(os.path.expanduser(path)))
            targets[path] = targets.get(path, False) or kind == 'write'
    if not targets:
        raise ValueError('Declare at least one read or write resource, or omit resources for exclusive execution.')
    return sorted(targets.items())


def parallel_commands(calls):
    """Whether all calls explicitly declare mutually compatible file effects."""
    groups = []
    try:
        for name, args in calls:
            if name not in {'run_command', 'execute_code'} or not isinstance(args, dict) or 'resources' not in args:
                return False
            group = command_resources(args)
            if any((write or other_write) and _overlap(path, other_path)
                   for path, write in group for prior in groups for other_path, other_write in prior):
                return False
            groups.append(group)
    except (TypeError, ValueError):
        return False
    return bool(groups)


def resources(name, args):
    write = (name == 'write_file' or name == 'file_ops' and args.get('action') in MUTATIONS)
    # Arbitrary code and tools without declared effects require exclusive access.
    if name in {'run_command', 'execute_code'}:
        return command_resources(args)
    if name in {'run_tests', 'download_file', 'download_via_click', 'create_chart', 'take_screenshot'}:
        return [('*', True)]
    if name == 'process_session':
        # A running command already holds its lifetime wildcard lease. The
        # session tool checks turn ownership before touching its stdin/process.
        return []
    from tools.registry import _TOOLS_REQUEREM_CONFIRMACAO
    if name in _TOOLS_REQUEREM_CONFIRMACAO:
        paths = [(os.path.normcase(os.path.realpath(args['output_path'])), True)] if isinstance(args.get('output_path'), str) and args['output_path'] else []
        return [('*', True), *paths]
    if name == 'file_ops' and args.get('action') == 'read' and isinstance(args.get('paths'), list) and args.get('path'):
        # A multi-read observes each file it returns, so later edits/writes are
        # guarded per file exactly as after single reads.
        from tools.file_ops import expand_read_paths
        files, _ = expand_read_paths(args['path'], args['paths'])
        return [(os.path.normcase(os.path.realpath(f)), False) for f in files]
    if name in {'file_ops', 'write_file', 'read_pdf', 'analyze_image', 'analyze_video', 'compare_field_across_files'}:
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


def retain_command_lease(identity, targets=None):
    """Hand the declared execution resources to a yielded session atomically."""
    token = 'command-session:' + identity
    with _lock:
        current = _current_lease.get()
        targets = list(targets if targets is not None else _leases.get(current, [('*', True)]))
        if any((write or other_write) and _overlap(path, other_path)
               for path, write in targets for key, group in _leases.items() if key != current
               for other_path, other_write in group):
            raise FileConflict('Another agent is using this resource; finish it before starting a command session.')
        _leases[token] = targets
    return token


def release_command_lease(token):
    with _lock:
        _leases.pop(token, None)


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
               for path, write in targets for key, group in _leases.items()
               for other_path, other_write in group
               if not (key.startswith('command-session:') and path.startswith('browser:'))):
            pending = [key.split(':', 1)[1] for key in _leases if key.startswith('command-session:')]
            if pending:
                raise FileConflict('Command session ' + pending[0] + ' is still running; '
                                   'poll or terminate it before accessing files or launching another command.')
            raise FileConflict('Another agent is using this resource; wait, reread it and retry.')
        # An edit naming expected_revision is checked against the exact bytes it was
        # read from by the edit itself, which answers a stale lines edit with the
        # current lines and a fresh revision instead of a bare "reread".
        revision_checked = name == 'file_ops' and args.get('action') == 'edit' and isinstance(args.get('expected_revision'), str)
        for path, write in targets:
            if write and path in observed and observed[path] != before.get(path) and not revision_checked:
                raise FileConflict('File changed since this agent read it; reread before editing.')
        _leases[token] = targets
    succeeded = False
    context_token = _current_lease.set(token)
    try:
        yield verify
        succeeded = True
    finally:
        _current_lease.reset(context_token)
        with _lock:
            try:
                if succeeded:
                    for path, _ in targets:
                        if path in before:
                            observed[path] = stamp(path)
            finally:
                _leases.pop(token, None)
