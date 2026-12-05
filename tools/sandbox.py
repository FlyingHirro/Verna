"""Sandbox for autonomous runs: a boundary the model cannot talk its way through.

Approvals decide whether a call may run; the sandbox decides where its effects may land.
While a sandboxed autonomous run is active:

- File tools write only inside the run's root (the project folder, or a scratch folder
  when the project folder is too broad to confine, such as the home folder).
- Commands and code (``run_command``, ``execute_code``, ``run_tests``) start in the root
  as confined processes: on Windows a Low integrity token, which cannot write to the
  user's normal files, inside a Job Object that cannot touch other windows, the clipboard,
  display settings or shutdown (``tools/sandbox_windows.py``). Where that confinement
  cannot be set up, commands are refused rather than run unconfined.
- Tools that act outside the root are refused: desktop control, opening apps, clipboard
  writes, downloads into Downloads, MCP tools, generated tools, and changes to memory,
  reminders and routines (those outlive the run).
- Each refusal is a strike. ``MAX_STRIKES`` strikes stop the run.

What it does not do: confined code can still read what the user can read and reach the
network, and anything it writes inside the root (scripts, git hooks, instruction files)
runs unconfined if the user later runs it outside the sandbox. The final message names
changes to the files that steer later turns or git (``sentinel_changes``).
"""
import contextlib
import contextvars
import hashlib
import os
import re
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

from tools import capabilities
from tools.registry import APP_ROOT, _inside, _real

MAX_STRIKES = 3
_SETTING_ID = 'sandbox'
_ENV = 'VERNA_SANDBOX'
_OFF, _ON = {'0', 'off', 'false', 'no'}, {'1', 'on', 'true', 'yes'}

_EXECUTION = {'run_command', 'execute_code', 'run_tests'}
_FILE_MUTATIONS = {'write', 'append', 'edit', 'move', 'rename', 'delete', 'mkdir'}
# Writes that stay in Verna's own task state (notes, plans, charts and screenshots in DATA_DIR).
_INTERNAL_WRITES = {'save_note', 'task_progress', 'create_chart', 'take_screenshot', 'update_plan',
                    'task_checkpoint', 'delete_note'}
_READ_ACTIONS = {'memory': {'get', 'list', 'search'}, 'routines': {'get', 'list'},
                 'reminders': {'listar'}, 'clipboard': {'get', 'read', 'ler', 'list'},
                 'desktop': {'screenshot', 'observe', 'windows', 'elements'}}
_OUTSIDE = {
    'desktop': 'controls other apps on the desktop',
    'desktop_open': 'opens files or pages in other apps',
    'open_app': 'starts other apps',
    'volume_control': 'changes system volume',
    'clipboard': 'changes the clipboard',
    'download_file': 'saves into the Downloads folder',
    'download_via_click': 'saves into the Downloads folder',
    'mcp': 'runs MCP servers outside the sandbox',
    'spotify': 'controls Spotify',
    'memory': 'changes personal memory, which outlives the run',
    'routines': 'schedules routines, which outlive the run',
    'reminders': 'schedules reminders, which outlive the run',
}
# Files inside the root that steer later turns or run code outside the sandbox.
_INSTRUCTION_FILES = {'agents.md', 'verna.md', 'claude.md'}
_GIT_SENTINELS = ('.git/config', '.git/hooks')


class SandboxUnavailable(RuntimeError):
    """OS confinement could not be set up; the command is refused, never run unconfined."""


@dataclass(frozen=True)
class Box:
    root: str          # real, case-normalized folder the run may write to
    shown: str         # the same folder as the user and the model see it
    scratch: bool = False  # the project folder was unsafe, so this is a scratch folder
    reason: str = ''   # why the project folder was not used


_current = contextvars.ContextVar('verna_sandbox', default=None)
_lock = threading.Lock()


# -- setting -------------------------------------------------------------

def env_override():
    value = os.environ.get(_ENV, '').strip().lower()
    return False if value in _OFF else True if value in _ON else None


def enabled():
    """On unless turned off in Settings or by VERNA_SANDBOX=off (read on every run)."""
    forced = env_override()
    if forced is not None:
        return forced
    try:
        from tools import workspace_store
        saved = workspace_store.get('setting', _SETTING_ID) or {}
    except Exception:  # An unreadable store must not turn the sandbox off.
        return True
    return saved.get('enabled', True) is not False


def set_enabled(flag):
    from tools import workspace_store
    saved = workspace_store.get('setting', _SETTING_ID) or {}
    workspace_store.save('setting', {**saved, 'enabled': bool(flag)}, _SETTING_ID)
    return enabled()


def state():
    forced = env_override()
    return {'enabled': enabled(), 'locked': forced is not None,
            'confinement': os_confinement_reason() or 'available'}


# -- the root ------------------------------------------------------------

def _data_dir():
    from tools.toolkit_support import DATA_DIR
    return _real(DATA_DIR)


def _system_folders():
    names = ('SystemRoot', 'ProgramFiles', 'ProgramFiles(x86)', 'ProgramData', 'ProgramW6432')
    return [_real(os.environ[name]) for name in names if os.environ.get(name)]


def unsafe_root(folder):
    """Why ``folder`` cannot be a sandbox root, or None.

    The whole root becomes writable to confined code, so it must be one project, not a
    place that holds the user's other files, Verna itself or its data.
    """
    if not isinstance(folder, str) or not folder.strip():
        return 'no project folder is open'
    root = _real(folder)
    if not os.path.isdir(root):
        return 'the project folder does not exist'
    if os.path.dirname(root) == root:
        return 'the project folder is a drive root'
    home = _real(str(Path.home()))
    if _inside(home, root):
        return 'the project folder is the home folder or holds it'
    if os.path.dirname(root) == home and os.path.basename(root) in {
            os.path.normcase(name) for name in ('Desktop', 'Documents', 'Downloads', 'OneDrive', 'Pictures',
                                                'Music', 'Videos', 'AppData', 'Favorites', 'Links')}:
        return 'the project folder is a whole personal folder of the home directory'
    temp = _real(tempfile.gettempdir())
    if root == temp:
        return 'the project folder is the temp folder'
    if (_inside(root, _real(os.path.join(str(home), 'AppData')))
            and not _inside(root, temp) and not _inside(root, _real(_scratch_base()))):
        return 'the project folder is inside AppData'
    app = _real(APP_ROOT)
    if _inside(root, app) or _inside(app, root):
        return "the project folder is Verna's own folder or holds it"
    data = _data_dir()
    if _inside(root, data) or _inside(data, root):
        return "the project folder is Verna's data folder or holds it"
    for system in _system_folders():
        if _inside(root, system) or _inside(system, root):
            return 'the project folder is a system folder'
    return None


def _scratch_base():
    if os.name == 'nt':
        from tools import sandbox_windows
        return str(sandbox_windows.low_folder() / 'scratch')
    return os.path.join(tempfile.gettempdir(), 'verna-sandbox', 'scratch')


def open_run(folder, run_id='run'):
    """The box for one autonomous run in ``folder``."""
    reason = unsafe_root(folder)
    if reason is None:
        return Box(_real(folder), str(Path(folder).expanduser().resolve()))
    safe_id = re.sub(r'[^A-Za-z0-9_-]', '_', str(run_id))[:80] or 'run'  # No dots: never '..'.
    scratch = Path(_scratch_base()) / safe_id
    scratch.mkdir(parents=True, exist_ok=True)
    return Box(_real(str(scratch)), str(scratch.resolve()), scratch=True, reason=reason)


def note(box):
    """What the model is told at the start of a sandboxed run."""
    where = (f'Your sandbox folder is {box.shown} ({box.reason}, so a scratch folder is used); '
             'use absolute paths inside it.' if box.scratch else f'Your sandbox folder is {box.shown}.')
    return (f'[SANDBOX] This autonomous run is sandboxed. {where} Files may be written only inside it, and '
            'commands run there as a confined process that cannot write anywhere else. Desktop control, '
            'opening apps, clipboard writes, downloads to Downloads, MCP tools, generated tools and changes '
            f'to memory, reminders or routines are refused. {MAX_STRIKES} refused actions stop the run, so do '
            'not retry or work around a refusal; report what you could not do.')


# -- the policy ----------------------------------------------------------

def _inside_box(path, box):
    return isinstance(path, str) and bool(path.strip()) and _inside(_real(path, box.root), box.root)


def _steering_file(path, box):
    """Instruction files and git's config/hooks: writing them steers what runs later, unconfined."""
    target = _real(path, box.root)
    relative = os.path.relpath(target, box.root).replace(os.sep, '/').lower()
    if os.path.basename(target).lower() in _INSTRUCTION_FILES:
        return True
    return any(relative == item or relative.startswith(item + '/') or f'/{item}' in '/' + relative
               for item in _GIT_SENTINELS)


def check(name, args, box):
    """None if ``name(args)`` may run in ``box``, otherwise why it is refused."""
    args = args if isinstance(args, dict) else {}
    action = args.get('action', args.get('acao'))
    if name in _READ_ACTIONS and action in _READ_ACTIONS[name]:
        return None
    if name in _OUTSIDE:
        return f'{name} {_OUTSIDE[name]}'
    if name in _EXECUTION:
        where = args.get('project') if name == 'run_tests' else args.get('cwd')
        if not _inside_box(where, box):
            return f'{name} must run inside the sandbox folder {box.shown}, not in {where or "an unknown folder"}'
        return None
    if name == 'process_session':
        if action in {None, 'poll', 'list'}:
            return None
        if not session_sandboxed(args.get('session_id')):
            return 'process_session can only drive commands started inside this sandbox'
        return None
    if name == 'file_ops' and action in _FILE_MUTATIONS or name == 'write_file':
        keys = ('path', 'destination') if action in {'move', 'rename'} else ('path',)
        for key in keys:
            target = args.get(key)
            if not _inside_box(target, box):
                return f'{name} may write only inside the sandbox folder {box.shown}, not {target}'
            if _steering_file(target, box):
                return (f'{name} may not change {target}: instruction files and git config/hooks steer what '
                        'runs later outside the sandbox')
        if action == 'delete' and _real(args.get('path'), box.root) == box.root:
            return 'file_ops may not delete the sandbox folder itself'
        return None
    if name in _INTERNAL_WRITES:
        return None
    if name == 'browser':
        return None  # Verna's own headless browser: network effects, downloads disabled.
    if capabilities.required(name, args) <= {'read', 'network'}:
        return None
    return f'{name} can act outside the sandbox (generated and unknown tools run unconfined)'


def refusal_message(reason, strikes):
    left = MAX_STRIKES - strikes
    tail = (f'{left} more refusal(s) stop the run.' if left > 0
            else 'That was the last allowed refusal; the run stops now.')
    return (f'Blocked by the sandbox: {reason}. Do not retry or work around it; finish what you can inside '
            f'the sandbox and report what remains. {tail}')


def stop_message(strikes):
    return (f'Modo autônomo interrompido pelo sandbox: {strikes} ações foram recusadas por tentar agir fora '
            'da pasta permitida. Confira o Histórico de ações para ver o que foi tentado.')


# -- scope and confinement -------------------------------------------------

def current():
    return _current.get()


@contextlib.contextmanager
def scope(box):
    """Commands started inside (and their background sessions) are confined to ``box``."""
    token = _current.set(box)
    try:
        yield box
    finally:
        _current.reset(token)


def session_sandboxed(session_id):
    try:
        from tools.process_session import origin
        source = origin(session_id)
    except Exception:
        return False
    return bool(source and source.get('sandboxed'))


_CREDENTIAL_NAME = re.compile(r'TOKEN|SECRET|PASSW|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|CREDENTIAL|_AUTH|^AUTH|'
                              r'SESSION_?KEY|COOKIE|SSH_AUTH_SOCK|WEBHOOK', re.IGNORECASE)


def confined_environment(env, box, temp, cache):
    """Inherited credentials stay out; temp and tool caches point at writable folders."""
    clean = {key: value for key, value in (env or os.environ).items() if not _CREDENTIAL_NAME.search(key)}
    clean.update({'TEMP': temp, 'TMP': temp, 'TMPDIR': temp, 'PIP_CACHE_DIR': os.path.join(cache, 'pip'),
                  'npm_config_cache': os.path.join(cache, 'npm'), 'UV_CACHE_DIR': os.path.join(cache, 'uv'),
                  'XDG_CACHE_HOME': cache, 'PYTHONPYCACHEPREFIX': os.path.join(cache, 'pycache'),
                  'VERNA_SANDBOX_ROOT': box.shown})
    return clean


def os_confinement_reason():
    """Why confined processes cannot start on this machine, or None."""
    if os.name != 'nt':
        return 'confined commands need Windows (Low integrity token and Job Object)'
    from tools import sandbox_windows
    return sandbox_windows.unavailable_reason()


def confined_command(box, cwd):
    """Check a confined start and return (temp, cache) folders for it."""
    reason = os_confinement_reason()
    if reason:
        raise SandboxUnavailable(f'Sandbox unavailable: {reason}. Commands are refused rather than run '
                                 'unconfined; turn the sandbox off in Settings to run them.')
    if not _inside_box(cwd, box):
        raise SandboxUnavailable(f'Sandboxed commands must start inside {box.shown}, not {cwd}.')
    from tools import sandbox_windows
    with _lock:
        sandbox_windows.prepare_root(box.root)
    return sandbox_windows.work_folders()


@contextlib.contextmanager
def confined_process(command, box, cwd=None, env=None, **_pipes):
    """A command started as a confined process in ``box`` (process_session's pipe interface)."""
    temp, cache = confined_command(box, cwd)
    from tools import sandbox_windows
    with sandbox_windows.confined_process(command, cwd, confined_environment(env, box, temp, cache)) as proc:
        yield proc


# -- what changed that matters after the run --------------------------------

def _digest(path):
    path = Path(path)
    if path.is_file():
        try:
            return hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            return 'unreadable'
    if path.is_dir():
        entries = []
        for child in sorted(path.rglob('*')):
            if child.is_file():
                entries.append(f'{child.relative_to(path).as_posix()}:{_digest(child)}')
        return hashlib.sha256('\n'.join(entries).encode()).hexdigest()
    return None


def _sentinels(root):
    root = Path(root)
    found = [root / item for item in _GIT_SENTINELS]
    try:
        found += [root / name for name in os.listdir(root) if name.lower() in _INSTRUCTION_FILES]
    except OSError:
        pass
    return found


def sentinel_snapshot(box):
    return {str(path): _digest(path) for path in _sentinels(box.root)}


def sentinel_changes(box, before):
    """Instruction files and git config/hooks that changed during the run."""
    after = sentinel_snapshot(box)
    return sorted(path for path in set(before) | set(after) if before.get(path) != after.get(path))
