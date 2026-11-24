"""Approval text for the Verna terminal: the header and action preview the app's modals show."""
import difflib

MAX_PREVIEW_LINES = 20
EXPIRED_TEXT = 'That request expired.'


def _head(text, limit=MAX_PREVIEW_LINES):
    lines = str(text).splitlines()
    out = lines[:limit]
    if len(lines) > limit:
        out.append(f'… ({len(lines) - limit} more lines)')
    return out


def _preview(name, args):
    """Return list of (style, line) for the action preview."""
    args = args or {}
    out = []
    edits = args.get('edits')
    if edits:
        for e in edits:
            old = str(e.get('find', e.get('old', '')))
            new = str(e.get('replacement', e.get('replace', e.get('new', ''))))
            diff = difflib.unified_diff(old.splitlines(), new.splitlines(), 'before', 'after', lineterm='', n=1)
            for line in diff:
                style = 'ansigreen' if line.startswith('+') and not line.startswith('+++') else \
                    'ansired' if line.startswith('-') and not line.startswith('---') else ''
                out.append((style, line))
    elif args.get('content') is not None:
        out.extend(('', l) for l in _head(args['content']))
    elif name == 'run_command' or args.get('command'):
        out.append(('', '$ ' + str(args.get('command', ''))))
    elif name == 'execute_code' or args.get('code'):
        out.extend(('', l) for l in _head(args.get('code', '')))
    return out


def _target(args):
    args = args or {}
    for k in ('path', 'file', 'filename', 'url', 'target', 'destination'):
        if args.get(k):
            return str(args[k])
    return ''


def confirm_header(event):
    """'Verna wants to run: <tool> (<action>) -> <target>' for a confirm event's data."""
    name = event.get('nome') or event.get('name') or 'tool'
    args = event.get('args') if isinstance(event.get('args'), dict) else {}
    action = args.get('action') or args.get('operation') or ''
    target = _target(args)
    return f'Verna wants to run: {name}' + (f' ({action})' if action else '') + (f' -> {target}' if target else '')
