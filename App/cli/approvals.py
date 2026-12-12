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
    if name == 'approve_actions':
        import json
        return [('', line) for line in json.dumps(args, indent=2, ensure_ascii=False).splitlines()]
    if name == 'request_access':
        out.extend(('', 'run: ' + str(item)) for item in args.get('commands') or [])
        out.extend(('', 'write in: ' + str(item)) for item in args.get('write_folders') or [])
        out.extend(('', 'fetch: ' + str(item)) for item in args.get('sites') or [])
        if args.get('reason'):
            out.append(('', 'why: ' + str(args['reason'])))
        return out
    if edits:
        for e in edits:
            old = str(e.get('find', e.get('old', '')))
            new = str(e.get('replacement', e.get('replace', e.get('new', ''))))
            diff = difflib.unified_diff(old.splitlines(), new.splitlines(), 'before', 'after', lineterm='', n=1)
            for line in diff:
                style = 'ansigreen' if line.startswith('+') and not line.startswith('+++') else \
                    'ansired' if line.startswith('-') and not line.startswith('---') else ''
                out.append((style, line))
    elif args.get('content') is not None or (name == 'file_ops' and args.get('text') is not None):
        out.extend(('', l) for l in _head(args['content'] if args.get('content') is not None else args['text']))
    elif name == 'run_command' or args.get('command') or args.get('argv'):
        argv = args.get('argv')
        text = ' '.join(str(part) for part in argv) if isinstance(argv, list) and not args.get('command') else args.get('command', '')
        out.append(('', '$ ' + str(text)))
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
    if name == 'approve_actions':
        return 'Approve only the listed actions, once each?'
    if name == 'request_access':
        return 'Verna asks once for access for this task (calls inside it will not ask again):'
    action = args.get('action') or args.get('operation') or ''
    target = _target(args)
    return f'Verna wants to run: {name}' + (f' ({action})' if action else '') + (f' -> {target}' if target else '')
