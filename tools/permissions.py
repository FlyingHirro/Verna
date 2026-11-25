"""Permission levels: one global setting deciding allow / ask / deny per tool call.

``tools.registry.requer_confirmacao`` still says which calls are risky; this
module decides what the active level does with them.

Levels
  read_only        Calls that write or execute are refused without a dialog.
  ask              Default. Risky calls show the approval dialog.
  trusted_project  Inside the active project folder, file changes and
                   commands/code run without a dialog; elsewhere like ``ask``.
  full_access      No dialogs.

At every level except read_only, mutations of Verna's own source (App/,
tools/, skills/, VERNA.md, config...) still ask. "Allow in this
conversation" grants are remembered per (tool, action) by the caller.
"""
import contextlib
import os
import threading

from tools import capabilities
from tools.registry import requer_confirmacao, _file_write_needs_confirmation, _real, _inside, APP_ROOT, \
    _APP_SCRATCH_DIRS

READ_ONLY, ASK, TRUSTED_PROJECT, FULL_ACCESS = 'read_only', 'ask', 'trusted_project', 'full_access'
LEVELS = (READ_ONLY, ASK, TRUSTED_PROJECT, FULL_ACCESS)
DEFAULT = ASK
LABELS = {READ_ONLY: 'Somente leitura', ASK: 'Perguntar', TRUSTED_PROJECT: 'Projeto confiável',
          FULL_ACCESS: 'Acesso total'}
ALLOW, CONFIRM, DENY = 'allow', 'ask', 'deny'
_SETTING_ID = 'permission_level'
_READ_ONLY_CAPABILITIES = frozenset({'read', 'network'})
_EXECUTION_TOOLS = {'run_command', 'execute_code', 'process_session'}
_lock = threading.Lock()
_cached = None


def get_level():
    global _cached
    with _lock:
        if _cached is None:
            try:
                from tools import workspace_store
                saved = workspace_store.get('setting', _SETTING_ID) or {}
                level = saved.get('level')
            except Exception:  # Unreadable store must not widen permissions.
                level = None
            _cached = level if level in LEVELS else DEFAULT
        return _cached


def set_level(level):
    global _cached
    if level not in LEVELS:
        raise ValueError(f'Unknown permission level: {level!r}')
    from tools import workspace_store
    workspace_store.save('setting', {'level': level}, _SETTING_ID)
    with _lock:
        _cached = level
    return level


@contextlib.contextmanager
def pinned(level):
    """Temporarily use ``level`` as the global level without persisting it (tests)."""
    global _cached
    if level not in LEVELS:
        raise ValueError(f'Unknown permission level: {level!r}')
    with _lock:
        previous, _cached = _cached, level
    try:
        yield
    finally:
        with _lock:
            _cached = previous


def grant_key(name, args):
    args = args if isinstance(args, dict) else {}
    return name, str(args.get('action', args.get('acao', '')) or '')


def _touches_app_source(name, args):
    """Whether a file mutation targets Verna's own source/config/instructions."""
    if name == 'file_ops':
        keys = ('path', 'destination')
    elif name == 'write_file':
        keys = ('path',)
    else:
        return False
    app_root = _real(APP_ROOT)
    for key in keys:
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            target = _real(value)
            if _inside(target, app_root) and not any(
                    _inside(target, os.path.join(app_root, folder)) for folder in _APP_SCRATCH_DIRS):
                return True
    return False


def _destructive_delete(args, workspace):
    """Deleting a folder (or anything recursively) cannot be undone from Changes."""
    if args.get('action') != 'delete':
        return False
    if args.get('recursive'):
        return True
    path = args.get('path')
    if not isinstance(path, str) or not path.strip():
        return True
    target = _real(path, workspace)
    return os.path.isdir(target) or target == _real(workspace)


def _session_cwd(args, workspace):
    """process_session write/terminate act where the session was started
    (by run_command/execute_code), not in the workspace the call names."""
    try:
        from tools.process_session import origin
        source = origin(args.get('session_id'))
    except Exception:
        source = None
    if not source:
        return None  # Unknown session: not provably inside the project.
    return (source.get('args') or {}).get('cwd') or workspace


def _inside_project(name, args, workspace):
    if not workspace:
        return False
    if name == 'file_ops':
        if _destructive_delete(args, workspace):
            return False
        paths = [args.get('path')] + ([args.get('destination')] if args.get('action') in {'move', 'rename'} else [])
        return all(isinstance(p, str) and p.strip() and not _file_write_needs_confirmation(p, workspace)
                   for p in paths)
    if name == 'write_file':
        path = args.get('path')
        return isinstance(path, str) and path.strip() and not _file_write_needs_confirmation(path, workspace)
    if name in _EXECUTION_TOOLS:
        cwd = _session_cwd(args, workspace) if name == 'process_session' else (args.get('cwd') or workspace)
        if not isinstance(cwd, str):
            return False
        real = _real(cwd, workspace)
        # Commands inside Verna's own folder can rewrite its source; that asks,
        # like file edits there do.
        app_root = _real(APP_ROOT)
        if _inside(real, app_root) and not any(_inside(real, os.path.join(app_root, folder))
                                               for folder in _APP_SCRATCH_DIRS):
            return False
        return _inside(real, _real(workspace))
    return False


def decide(name, args=None, workspace=None, level=None, grants=()):
    """Return ALLOW, CONFIRM or DENY for one tool call."""
    args = args if isinstance(args, dict) else {}
    level = level if level in LEVELS else get_level()
    if level == READ_ONLY:
        return DENY if capabilities.required(name, args) - _READ_ONLY_CAPABILITIES else ALLOW
    if not requer_confirmacao(name, args, workspace):
        return ALLOW
    if _touches_app_source(name, args):
        return CONFIRM  # Self-modification always asks, even at full access.
    if grant_key(name, args) in grants:
        return ALLOW
    if level == FULL_ACCESS:
        return ALLOW
    if level == TRUSTED_PROJECT and _inside_project(name, args, workspace):
        return ALLOW
    return CONFIRM


def denial_message(name):
    return (f'Blocked: the permission level is "{LABELS[READ_ONLY]}" (read-only), so {name} cannot write, '
            'execute or change anything. Do not retry or work around it; tell the user what would be needed.')
