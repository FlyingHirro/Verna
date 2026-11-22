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
    return [c for c in conversation_store.listar_conversas() if c['id'] in wanted]


def trusted_folder(folder):
    if folder is None:
        return None
    norm = normalize(folder)
    if Path(norm).anchor == norm or same_folder(norm, str(Path.home())):
        return None
    return norm
