"""Permission levels: one global setting deciding allow / ask / deny per tool call.

``tools.registry.requer_confirmacao`` still says which calls are risky; this
module decides what the active level does with them.

Levels
  read_only        Calls that write or execute are refused without a dialog.
  ask              Default. Risky calls show the approval dialog.
  trusted_project  Inside the active project folder, file changes and
                   commands/code run without a dialog; elsewhere like ``ask``.
  yolo             Everything is approved automatically: no dialogs, no
                   exceptions (secrets, Verna's own source, unseen URLs...).

At ask and trusted_project, mutations of Verna's own source (App/,
tools/, skills/, VERNA.md, config...) still ask. "Allow in this
conversation" grants are remembered per (tool, action) by the caller.
"""
import contextlib
import os
import re
import shlex
import threading
from urllib.parse import urlsplit

from tools import capabilities
from tools.registry import requer_confirmacao, _file_write_needs_confirmation, _real, _inside, APP_ROOT, \
    _APP_SCRATCH_DIRS

READ_ONLY, ASK, TRUSTED_PROJECT, YOLO = 'read_only', 'ask', 'trusted_project', 'yolo'
LEVELS = (READ_ONLY, ASK, TRUSTED_PROJECT, YOLO)
DEFAULT = ASK
LABELS = {READ_ONLY: 'Somente leitura', ASK: 'Perguntar', TRUSTED_PROJECT: 'Projeto confiável',
          YOLO: 'YOLO'}
_ALIASES = {'full_access': YOLO}  # The level's former name, still in saved settings and old scripts.
ALLOW, CONFIRM, DENY = 'allow', 'ask', 'deny'
_SETTING_ID = 'permission_level'
_READ_ONLY_CAPABILITIES = frozenset({'read', 'network'})
_EXECUTION_TOOLS = {'run_command', 'execute_code', 'process_session'}
_lock = threading.Lock()
_cached = None


def normalize(level):
    """The level a name refers to, accepting its former names; anything else is returned unchanged."""
    return _ALIASES.get(level, level) if isinstance(level, str) else level


def get_level():
    global _cached
    with _lock:
        if _cached is None:
            try:
                from tools import workspace_store
                saved = workspace_store.get('setting', _SETTING_ID) or {}
                level = normalize(saved.get('level'))
            except Exception:  # Unreadable store must not widen permissions.
                level = None
            _cached = level if level in LEVELS else DEFAULT
        return _cached


def set_level(level):
    global _cached
    level = normalize(level)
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
    level = normalize(level)
    if level not in LEVELS:
        raise ValueError(f'Unknown permission level: {level!r}')
    with _lock:
        previous, _cached = _cached, level
    try:
        yield
    finally:
        with _lock:
            _cached = previous


_SHELL_CHAINING = re.compile(r'[;&|<>`\r\n]|\$\(')
_INTERPRETERS = {'python', 'python3', 'py', 'pythonw'}
_FETCH_TOOLS = {'fetch_page', 'fetch_page_js', 'browser'}
_FILE_MUTATIONS = {'write', 'append', 'edit', 'move', 'rename', 'delete', 'mkdir'}


def _folder(value):
    return os.path.normcase(os.path.abspath(os.path.expanduser(value))) if isinstance(value, str) and value.strip() else ''


def command_identity(args):
    """What one approval of a command covers: its program and subcommand.

    ``python -m pytest -q`` and ``python -m pytest tests/x.py`` share ``python -m pytest``;
    ``Remove-Item x`` is never covered by approving ``dir``. Chained or redirected shell text
    can hide any command, so it is only ever covered verbatim.
    """
    argv = args.get('argv')
    if isinstance(argv, list) and argv and all(isinstance(item, str) for item in argv):
        tokens = list(argv)
    else:
        text = str(args.get('command') or '').strip()
        if not text or _SHELL_CHAINING.search(text):
            return text
        try:
            tokens = shlex.split(text, posix=False)
        except ValueError:
            return text
    if not tokens:
        return ''
    program = re.sub(r'\.(exe|cmd|bat|ps1)$', '', os.path.basename(tokens[0].strip('"\'')).lower())
    rest = [token.strip('"\'') for token in tokens[1:]]
    if program in _INTERPRETERS:
        program = 'python'
        if rest[:1] == ['-m'] and len(rest) > 1:
            return f'python -m {rest[1]}'
    first = next((token for token in rest if not _is_flag(token)), None)
    return f'{program} {first}' if first else program


def _is_flag(token):
    """-x, --long, and Windows switches such as /b, /s, /Q:A."""
    return token.startswith('-') or bool(re.fullmatch(r'/[A-Za-z?]{1,3}(:.*)?', token))


def _site(url):
    try:
        return (urlsplit(str(url)).hostname or '').lower()
    except ValueError:
        return ''


def grant_key(name, args):
    """The identity an 'allow in this conversation' answer is remembered under."""
    args = args if isinstance(args, dict) else {}
    if name == 'run_command':
        return name, command_identity(args), _folder(args.get('cwd'))
    if name == 'execute_code':
        return name, str(args.get('language') or ''), _folder(args.get('cwd'))
    if name in _FETCH_TOOLS and args.get('url'):
        return 'fetch', _site(args['url'])
    if name in {'file_ops', 'write_file'} and (name == 'write_file' or args.get('action') in _FILE_MUTATIONS):
        path = args.get('path')
        return name, str(args.get('action') or 'write'), _folder(os.path.dirname(path)) if isinstance(path, str) else ''
    return name, str(args.get('action', args.get('acao', '')) or '')


def grant_scope(name, args):
    """Plain words for what 'always' would approve, shown on the approval."""
    args = args if isinstance(args, dict) else {}
    key = grant_key(name, args)

    def shown(value):
        return os.path.abspath(os.path.expanduser(value)) if isinstance(value, str) and value.strip() else 'this folder'

    if name == 'run_command':
        return f'`{key[1]}` in {shown(args.get("cwd"))}'
    if name == 'execute_code':
        return f'any {key[1] or "script"} code in {shown(args.get("cwd"))}'
    if key[0] == 'fetch':
        return f'pages on {key[1] or "this site"}'
    if name in {'file_ops', 'write_file'} and len(key) == 3:
        path = args.get('path')
        return f'{key[1]} files in {shown(os.path.dirname(path)) if isinstance(path, str) else "this folder"}'
    return f'{name} {key[1]}'.strip()


def _mentions_app_root(text):
    if not isinstance(text, str) or not text:
        return False
    lowered = os.path.normcase(text.replace('/', os.sep))
    root = os.path.normcase(os.path.abspath(APP_ROOT))
    return root in lowered


def _touches_app_source(name, args):
    """Whether a call can change Verna's own source, config or instructions.

    File tools are checked by target path. Anything that executes code is checked by
    where it runs and by whether its text names the application folder: running in
    that folder, a relative path is enough to rewrite the agent's own rules.
    """
    app_root = _real(APP_ROOT)

    def in_app(value):
        if not isinstance(value, str) or not value.strip():
            return False
        target = _real(value)
        return _inside(target, app_root) and not any(
            _inside(target, os.path.join(app_root, folder)) for folder in _APP_SCRATCH_DIRS)

    if name == 'file_ops':
        return any(in_app(args.get(key)) for key in ('path', 'destination'))
    if name == 'write_file':
        return in_app(args.get('path'))
    if name in _EXECUTION_TOOLS or name == 'run_tests':
        where = args.get('project') if name == 'run_tests' else args.get('cwd')
        if name == 'process_session':
            where = _session_cwd(args, None)
        argv = args.get('argv')
        text = ' '.join(str(part) for part in argv) if isinstance(argv, list) else ''
        return (in_app(where) or _mentions_app_root(args.get('command')) or _mentions_app_root(args.get('code'))
                or _mentions_app_root(text))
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
    if name in _EXECUTION_TOOLS or name == 'run_tests':
        if name == 'process_session':
            cwd = _session_cwd(args, workspace)
        else:
            cwd = (args.get('project') if name == 'run_tests' else args.get('cwd')) or workspace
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
    level = normalize(level)
    level = level if level in LEVELS else get_level()
    if level == YOLO:
        return ALLOW  # Anything goes: secrets, Verna's own source, everything.
    from tools.sensitive import sensitive_read
    if sensitive_read(name, args, workspace):
        return CONFIRM  # Reading secrets is not writing, but it is never silent.
    if level == READ_ONLY:
        # argv-only read-only probes (git log/status/diff, wc, ps) are allowed at this level.
        return DENY if capabilities.effective_required(name, args, READ_ONLY) - _READ_ONLY_CAPABILITIES else ALLOW
    if not requer_confirmacao(name, args, workspace):
        return ALLOW
    if _touches_app_source(name, args):
        return CONFIRM  # Self-modification asks at every level below yolo.
    if grant_key(name, args) in grants:
        return ALLOW
    if level == TRUSTED_PROJECT and _inside_project(name, args, workspace):
        return ALLOW
    return CONFIRM


def unseen_egress(name, args, seen, level=None, grants=(), tainted=True):
    """Whether a fetch or browser navigation goes to a URL nobody has shown this conversation.

    ``seen(url)`` says whether the URL came from the user, a search result or a page already
    read. Once untrusted content or secrets are in the conversation (``tainted``), a URL the
    model composed itself can carry data out (``?d=<secret>``), so it asks, unless the site
    was granted or the level is yolo. Before that, nothing could have instructed it.
    """
    args = args if isinstance(args, dict) else {}
    url = args.get('url')
    if not tainted or name not in _FETCH_TOOLS or not isinstance(url, str) or not url.strip():
        return False
    if name == 'browser' and args.get('action') not in {'open', 'navigate', 'new_tab'}:
        return False
    level = normalize(level)
    level = level if level in LEVELS else get_level()
    if level == YOLO or grant_key(name, args) in grants:
        return False
    return not seen(url)


# Results that bring text nobody vetted into the conversation.
UNTRUSTED_SOURCES = frozenset({'fetch_page', 'fetch_page_js', 'web_search', 'image_search', 'browser', 'mcp',
                               'gmail_manager', 'download_file', 'download_via_click', 'analyze_video'})
_READERS = {'file_ops', 'read_pdf', 'analyze_image', 'analyze_video', 'compare_field_across_files', 'repo_map'}


def taints(name, args, workspace=None):
    """Whether a successful call puts untrusted content or secrets into the conversation."""
    args = args if isinstance(args, dict) else {}
    from tools.sensitive import sensitive_read
    if name in UNTRUSTED_SOURCES or sensitive_read(name, args, workspace):
        return True
    if name in _READERS and (name != 'file_ops' or args.get('action') in {'read', 'grep', 'csv'}):
        path = args.get('path')
        return isinstance(path, str) and bool(path.strip()) and not (
            workspace and _inside(_real(path, workspace), _real(workspace)))
    return False


def new_envelope():
    return {'commands': set(), 'write_roots': [], 'sites': set()}


def envelope_covers(name, args, envelope, workspace=None):
    """Whether a call falls inside the access the user approved once for this conversation.

    Commands are matched by program and subcommand (``python -m pytest``), run in the
    workspace or an approved folder; writes by approved folder; fetches by site. Code
    execution is never covered (it can do anything), nor is Verna's own source.
    """
    args = args if isinstance(args, dict) else {}
    if not envelope or _touches_app_source(name, args):
        return False
    roots = [_real(root) for root in envelope.get('write_roots', ())]
    places = roots + ([_real(workspace)] if workspace else [])
    if name == 'run_command':
        cwd = args.get('cwd') or workspace
        return (command_identity(args) in envelope.get('commands', ()) and isinstance(cwd, str)
                and any(_inside(_real(cwd, workspace), place) for place in places))
    if name == 'run_tests':
        return 'run_tests' in envelope.get('commands', ())
    if name in {'file_ops', 'write_file'} and (name == 'write_file' or args.get('action') in _FILE_MUTATIONS - {'delete'}):
        keys = ('path', 'destination') if args.get('action') in {'move', 'rename'} else ('path',)
        return all(isinstance(args.get(key), str) and any(_inside(_real(args[key], workspace), root) for root in roots)
                   for key in keys)
    if name in _FETCH_TOOLS and args.get('url'):
        return _site(args['url']) in envelope.get('sites', ())
    return False


def effective(level):
    """The level in force: ``level`` if it names one, else the global setting."""
    level = normalize(level)
    return level if level in LEVELS else get_level()


def autonomous_level(level):
    """Autonomy controls iteration, never authority. Explicit read-only wins."""
    if get_level() == READ_ONLY:
        return READ_ONLY
    return effective(level)


def capped(level, ceiling):
    """Apply a trusted task ceiling. Legacy tasks lack provenance and start at Ask or lower."""
    ceiling = normalize(ceiling)
    return min(effective(level), ceiling if ceiling in LEVELS else ASK, key=LEVELS.index)


def denial_message(name):
    return (f'Blocked: the permission level is "{LABELS[READ_ONLY]}" (read-only), so {name} cannot write, '
            'execute or change anything. Do not retry or work around it; tell the user what would be needed.')
