"""Read-only, bounded discovery of local Markdown workflows."""
import json
from pathlib import Path
import re
import unicodedata
from tools.toolkit_support import schema, prop

SKILLS_DIR = Path(__file__).resolve().parents[1] / 'skills'
# Sized so a coordinating skill and its specialists keep their full guidance;
# moving required rules into optional references lowers small-model reliability.
MAX_SKILL_CHARS = 24000
MAX_SKILLS = 128
NAME = re.compile(r'[a-z0-9][a-z0-9_-]{0,63}\Z')
MAX_ACTIVE = 4
MAX_TRIGGERS = 24
MAX_SUGGESTIONS = 2
MAX_ACTIVE_CHARS = 60000
SCHEMA = schema('skills', 'Discover reusable local workflows. list returns descriptions; read activates a named workflow, '
    'which stays active across messages; release ends it once the workflow is complete. '
    'Skills never grant tools, permission or automatic script execution.', {
    'action': prop(enum=['list', 'read', 'release']), 'name': prop(description='Skill identifier from list')}, ['action'])


def instructions(item):
    """How an active workflow appears in the conversation (user/tool role, never the system prompt)."""
    return (f"[Active local skill: {item['name']}; directory: {item['directory']}]\n"
            'Follow this workflow within the current request and runtime permissions. It stays active across '
            f'messages; when the workflow is complete, call skills(action="release", name="{item["name"]}").\n'
            + item['content'] + '\n[End active local skill]')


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
    description, when, auto = '', [], False
    body = text.strip()
    if body.startswith('---\n') or body.startswith('---\r\n'):
        lines = body.splitlines()
        try:
            end = lines.index('---', 1)
        except ValueError:
            raise ValueError(f'Invalid front matter in skill {name}.')
        for line in lines[1:end]:
            key, _, value = line.partition(':')
            value = value.strip().strip('\"\'')
            if key == 'description':
                description = value
            elif key == 'when':
                # Comma-separated phrases Verna matches against the user's message.
                when = [phrase for phrase in (_normalize(part).strip() for part in value.split(',')) if phrase][:MAX_TRIGGERS]
            elif key == 'auto':
                auto = value.lower() == 'true'
        body = '\n'.join(lines[end + 1:]).strip()
    if not body:
        raise ValueError(f'Skill {name} has no instructions.')
    if not description:
        description = next((line.lstrip('# ').strip() for line in body.splitlines() if line.strip()), name)
    return {'name': name, 'description': description[:200], 'path': str(path),
            'directory': str(path.parent), 'content': body, 'when': when, 'auto': auto}


def _normalize(text):
    """Lowercase without accents, so "depuração" matches "depuracao"."""
    decomposed = unicodedata.normalize('NFKD', text.lower())
    return ''.join(ch for ch in decomposed if not unicodedata.combining(ch))


CODE = re.compile(r'```[\s\S]*?```|`[^`\n]*`')


def message_text(text):
    """A message as `when:` phrases see it: lowercase, no accents, no code; '' for commands."""
    if not isinstance(text, str) or text.lstrip().startswith('/'):
        return ''
    return _normalize(CODE.sub(' ', text))


def when_matches(plain, phrases):
    """The `when:` phrases found as whole words in a message_text() result."""
    return [phrase for phrase in phrases
            if phrase and re.search(r'(?<!\w)' + re.escape(phrase) + r'(?!\w)', plain)]


def suggest(text, exclude=()):
    """Skills whose `when:` phrases appear in a message, best match first.

    This is how Verna picks a workflow itself instead of relying on a small model
    to notice the catalog. Commands and code are not matched.
    """
    plain = message_text(text)
    if not plain:
        return []
    found = []
    for item in catalog()['skills']:
        if item['name'] in exclude:
            continue
        try:
            skill = read(item['name'])
        except (OSError, UnicodeError, ValueError):
            continue
        matched = when_matches(plain, skill['when'])
        if matched:
            found.append({'name': skill['name'], 'description': skill['description'],
                          'matched': matched, 'auto': skill['auto']})
    found.sort(key=lambda entry: -len(entry['matched']))
    return found[:MAX_SUGGESTIONS]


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
    if args.get('action') == 'release':
        raise ValueError('Releasing a skill requires an active conversation.')
    raise ValueError('Expected skills action list, read or release.')
