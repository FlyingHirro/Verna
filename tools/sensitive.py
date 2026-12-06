"""Where secrets live: reads of these paths need a human, whatever tool does the reading.

A prompt-injected model that can read ``~/.ssh`` or Verna's own data folder and then
fetch a URL can leak them without a single click. Reading the user's project stays
free; credentials, key stores, browser profiles and dotenv files do not.
"""
import fnmatch
import os
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]

# Folders under the home directory that hold credentials, tokens or other agents' state.
_HOME_DIRS = ('.verna', '.ssh', '.aws', '.gnupg', '.azure', '.kube', '.docker', '.codex', '.claude',
              '.config', '.git-credentials', '.netrc', '.pgpass', '.npmrc', '.pypirc')
# Under %APPDATA% / %LOCALAPPDATA%: browser profiles and OS credential stores (never Temp).
_APPDATA_DIRS = (('Roaming',), ('Local', 'Google'), ('Local', 'Microsoft', 'Edge'),
                 ('Local', 'Microsoft', 'Credentials'), ('Local', 'BraveSoftware'), ('Local', 'Mozilla'))
_FILE_PATTERNS = ('.env', '.env.*', '*credential*', '*secret*', '*token*.json', 'id_rsa*', 'id_ed25519*',
                  'id_ecdsa*', '*.pem', '*.key', '*.pfx', '*.p12', '*.kdbx', '.netrc', '.pgpass', '.npmrc',
                  '.pypirc', '.git-credentials')
_FILE_EXCEPTIONS = ('.env.example', '.env.sample', '.env.template')
# Read-only tools and the arguments that name what they read.
READ_TOOLS = {'file_ops': ('path', 'destination'), 'read_pdf': ('path',), 'analyze_image': ('path',),
              'repo_map': ('path',),
              'analyze_video': ('path',), 'compare_field_across_files': ('path', 'paths', 'files')}
_SEARCHES = {'list', 'glob', 'grep'}


def _norm(path):
    return os.path.normcase(os.path.realpath(os.path.expanduser(str(path))))


def _inside(path, root):
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:
        return False


def _roots():
    home = Path.home()
    roots = [home / name for name in _HOME_DIRS]
    roots += [home.joinpath('AppData', *parts) for parts in _APPDATA_DIRS]
    roots.append(APP_ROOT / 'config')
    data = os.environ.get('VERNA_DATA_DIR')
    if data:
        roots.append(Path(data))
    return [_norm(root) for root in roots]


def sensitive_file(path):
    """Whether this one path is, or sits inside, a known secret store."""
    target = _norm(path)
    if any(_inside(target, root) for root in _roots()):
        return True
    name = os.path.basename(target)
    if name in _FILE_EXCEPTIONS:
        return False
    return any(fnmatch.fnmatch(name, pattern) for pattern in _FILE_PATTERNS)


def _search_reaches_secrets(path):
    """A list/glob/grep rooted at the home folder or above walks into the secret stores.

    Verna's own config folder is left out here: searching the Verna repository is
    ordinary development work, while reading a config file directly still asks.
    """
    target = _norm(path)
    config = _norm(APP_ROOT / 'config')
    return any(_inside(root, target) for root in _roots() if root != config)


def _paths(name, args, workspace):
    base = args.get('path') if name == 'file_ops' and isinstance(args.get('paths'), list) else workspace
    for key in READ_TOOLS.get(name, ()):
        value = args.get(key)
        values = value if isinstance(value, list) else [value]
        for item in values:
            if isinstance(item, str) and item.strip():
                if key in {'paths', 'files'} and base and not os.path.isabs(os.path.expanduser(item)):
                    item = os.path.join(base, item)
                elif not os.path.isabs(os.path.expanduser(item)) and workspace:
                    item = os.path.join(workspace, item)
                yield item


def sensitive_read(name, args, workspace=None):
    """Whether this read-only call would read secrets."""
    if name not in READ_TOOLS or not isinstance(args, dict):
        return False
    if name == 'file_ops' and args.get('action') not in {'read', 'csv', 'stat'} | _SEARCHES:
        return False
    for path in _paths(name, args, workspace):
        if sensitive_file(path):
            return True
        searches = (name == 'file_ops' and args.get('action') in _SEARCHES) or name == 'repo_map'
        if searches and _search_reaches_secrets(path):
            return True
    return False
