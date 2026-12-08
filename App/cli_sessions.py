"""Per-conversation session folders for the Verna CLI."""
import os
from pathlib import Path

from tools import conversation_store, workspace_store


def normalize(folder):
    return str(Path(folder).expanduser().resolve())


def _key(folder):
    return os.path.normcase(normalize(folder))


def same_folder(a, b):
    return _key(a) == _key(b)


def bind(conversation_id, folder):
    workspace_store.save('session', {'folder': normalize(folder)}, str(conversation_id))


def folder_for(conversation_id):
    record = workspace_store.get('session', str(conversation_id))
    return record.get('folder') if record else None


def _contains(parent, child):
    parent, child = _key(parent), _key(child)
    return child == parent or child.startswith(parent.rstrip(os.sep + '/') + os.sep)


def enclosing_project(folder):
    best = None
    for project in workspace_store.listing('project'):
        root = project.get('folder')
        if root and _contains(root, folder) and (best is None or len(_key(root)) > len(_key(best['folder']))):
            best = project
    return best


def conversations_for(folder):
    wanted = {int(r['id']) for r in workspace_store.listing('session')
              if r.get('folder') and r['id'].isdigit() and same_folder(r['folder'], folder)}
    project = enclosing_project(folder)
    if project:
        links, _ = workspace_store.project_members(None)
        wanted |= {cid for cid, pid in links.items() if pid == project['id']}
    conversations = [c for c in conversation_store.listar_conversas() if c['id'] in wanted]
    try:  # The newest task of each listed conversation: an interrupted one is shown on the home screen.
        latest = {}
        for task in workspace_store.listing('task', conversation_id=[c['id'] for c in conversations]):
            latest.setdefault(task.get('conversation_id'), task.get('status'))
        for conversation in conversations:
            if latest.get(conversation['id']) == 'interrupted':
                conversation['task_status'] = 'interrupted'
    except (OSError, ValueError, KeyError):
        pass
    return conversations


_SYSTEM_FOLDERS = ('SystemRoot', 'ProgramFiles', 'ProgramFiles(x86)', 'ProgramW6432', 'ProgramData')
# The Linux counterparts: never a trusted project, nor anything inside them.
_POSIX_SYSTEM_FOLDERS = ('/bin', '/boot', '/dev', '/etc', '/lib', '/lib32', '/lib64', '/libx32', '/opt',
                         '/proc', '/run', '/sbin', '/srv', '/sys', '/usr', '/var')


def trusted_folder(folder):
    """The session folder as the "trusted project" folder, or None where that would be unsafe:
    a drive root, the home folder or any folder above it (e.g. C:\\Users), and system folders
    (Windows: %SystemRoot%, Program Files, Program Files (x86), ProgramData; Linux: /etc, /usr,
    /var, /opt and the like) and what is inside them."""
    if folder is None:
        return None
    norm = normalize(folder)
    if Path(norm).anchor == norm or _contains(norm, str(Path.home())):
        return None
    systems = [os.environ.get(variable) for variable in _SYSTEM_FOLDERS]
    if os.name != 'nt':
        systems += _POSIX_SYSTEM_FOLDERS
    if any(system and _contains(system, norm) for system in systems):
        return None
    return norm
