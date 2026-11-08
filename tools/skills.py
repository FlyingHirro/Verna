"""Read-only, bounded discovery of local Markdown workflows."""
import json
from pathlib import Path
import re
from tools.toolkit_support import schema, prop

SKILLS_DIR = Path(__file__).resolve().parents[1] / 'skills'
MAX_SKILL_CHARS = 6000
MAX_SKILLS = 32
NAME = re.compile(r'[a-z0-9][a-z0-9_-]{0,63}\Z')
SCHEMA = schema('skills', 'Discover reusable local workflows. list returns descriptions; read loads a named workflow for this turn. Skills never grant tools, permission or automatic script execution.', {
    'action': prop(enum=['list', 'read']), 'name': prop(description='Skill identifier from list')}, ['action'])


def _path(name):
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ValueError('Invalid skill name; use a name from skills list.')
    root = SKILLS_DIR.resolve()
    for path in (root / name / 'SKILL.md', root / (name + '.md')):
        resolved = path.resolve()
        if not resolved.is_relative_to(root):
            raise ValueError('Skill path escapes the skills directory.')
        if resolved.is_file():
            return resolved
    raise ValueError(f'Skill not found: {name}. Use /skills to list available skills.')


def read(name):
    path = _path(name)
    with path.open(encoding='utf-8-sig') as source:
        text = source.read(MAX_SKILL_CHARS + 1)
    if not text.strip() or len(text) > MAX_SKILL_CHARS:
        raise ValueError(f'Skill {name} must contain 1..{MAX_SKILL_CHARS} characters.')
    description = ''
    body = text.strip()
    if body.startswith('---\n') or body.startswith('---\r\n'):
        lines = body.splitlines()
        try:
            end = lines.index('---', 1)
        except ValueError:
            raise ValueError(f'Invalid front matter in skill {name}.')
        for line in lines[1:end]:
            if line.startswith('description:'):
                description = line.partition(':')[2].strip().strip('\"\'')
        body = '\n'.join(lines[end + 1:]).strip()
    if not body:
        raise ValueError(f'Skill {name} has no instructions.')
    if not description:
        description = next((line.lstrip('# ').strip() for line in body.splitlines() if line.strip()), name)
    return {'name': name, 'description': description[:200], 'path': str(path),
            'directory': str(path.parent), 'content': body}


def catalog():
    if not SKILLS_DIR.is_dir():
        return {'skills': [], 'errors': [], 'has_more': False}
    # Only the application skill root is trusted. Never search arbitrary project
    # references or execute Python while discovering workflows.
    names = sorted({p.stem if p.is_file() else p.name for p in SKILLS_DIR.iterdir()
                    if NAME.fullmatch(p.stem if p.is_file() else p.name)
                    and (p.suffix == '.md' if p.is_file() else (p / 'SKILL.md').is_file())})
    items, errors = [], []
    for name in names[:MAX_SKILLS]:
        try:
            item = read(name)
            items.append({k: item[k] for k in ('name', 'description')})
        except (OSError, UnicodeError, ValueError) as exc:
            errors.append({'name': name, 'error': str(exc)[:300]})
    return {'skills': items, 'errors': errors, 'has_more': len(names) > MAX_SKILLS}


def run(args):
    if args.get('action') == 'list':
        return json.dumps(catalog(), ensure_ascii=False)
    if args.get('action') == 'read':
        return json.dumps(read(args.get('name')), ensure_ascii=False)
    raise ValueError('Expected skills action list or read.')
