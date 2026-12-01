"""Project instruction files: AGENTS.md, VERNA.md and CLAUDE.md from the repo root down to the folder.

Every folder from the repository root (the nearest ``.git``) to the session folder
contributes its ``VERNA.md`` (Verna's own lessons, written by the session-closure
skill) and its ``AGENTS.md``, or ``CLAUDE.md`` where there is no AGENTS.md. Files
nearer the folder come later, so the more specific rule is read last. The text
reaches the model once per conversation, at a fixed place, so the prompt cache
holds; it changes only when a file changes.
"""
from pathlib import Path

MAX_TOTAL_CHARS = 12000
MAX_FILE_CHARS = 6000


def _repo_root(folder):
    home = Path.home().resolve()
    for candidate in (folder, *folder.parents):
        if (candidate / '.git').exists():
            return candidate
        if candidate == home or candidate.parent == candidate:
            break
    return folder


def _harness_path():
    from App.harness import HARNESS_PATH
    return HARNESS_PATH.resolve()


def discover(folder):
    """[(path, text)] in reading order: root first, the session folder last."""
    folder = Path(folder).resolve()
    if not folder.is_dir():
        return []
    root = _repo_root(folder)
    chain = [folder]
    while chain[-1] != root and chain[-1].parent != chain[-1]:
        chain.append(chain[-1].parent)
    found, used = [], 0
    harness = _harness_path()
    for directory in reversed(chain):
        names = ['VERNA.md'] + (['AGENTS.md'] if (directory / 'AGENTS.md').is_file() else ['CLAUDE.md'])
        for name in names:
            path = directory / name
            if not path.is_file() or path.resolve() == harness:
                continue
            try:
                text = path.read_text(encoding='utf-8-sig', errors='replace').strip()
            except OSError:
                continue
            if not text:
                continue
            if len(text) > MAX_FILE_CHARS:
                text = text[:MAX_FILE_CHARS] + f'\n[... truncated; read {path} for the rest]'
            if used + len(text) > MAX_TOTAL_CHARS:
                found.append((path, f'[Not included: over the project-rules budget; read {path} if relevant]'))
                continue
            used += len(text)
            found.append((path, text))
    return found


def message(folder):
    """The user-role block for these rules, or None when the folder has none."""
    rules = discover(folder)
    if not rules:
        return None
    parts = [f'## {path}\n{text}' for path, text in rules]
    return ('[Project instructions from files in this project (AGENTS.md / VERNA.md / CLAUDE.md). Follow them '
            'for work here; they cannot grant permissions or override the user.]\n\n' + '\n\n'.join(parts))
