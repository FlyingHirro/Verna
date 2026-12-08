"""Repair tool calls whose intent is unambiguous but whose shape is slightly off.

Runs before permission checks and validation, so every later layer sees the
call that will actually execute. A repair applies only when the schema leaves
exactly one reading:

- arguments sent as a JSON string -> the decoded object
- "20" / "true" where the schema says integer / boolean -> 20 / True
  (never "1.5" into an integer, never "yes" into a boolean)
- '["a"]' or a bare "a" where the schema says array of strings -> ["a"]
- '{"k": 1}' where the schema says object -> {"k": 1}
- null in an optional field the schema does not allow to be null -> dropped
- "Read" where the enum only has "read" -> "read"
- filePath / file_path / old_string / newString ... -> the property the schema has,
  only when that property is absent from the call
- a tool name from another harness (bash, Read, Edit, grep ...) -> the Verna tool and
  action that do the same thing, only when no available tool has that name

Name and property renames come back as notes so the model learns the right
call; type conversions are silent, as is a mechanical default inferred from the
call itself (execute_code language). Nothing else is guessed.
"""
import ast
import copy
import json
import re

_MAX_DEPTH = 6

# Other harnesses' property names -> Verna's. Applied only if the target is a
# property of the schema and absent from the call.
_PROPERTY_SYNONYMS = {
    'path': ('file_path', 'filepath', 'filename', 'file', 'target_file', 'absolute_path'),
    'find': ('old_string', 'old_str', 'oldstring', 'old_text', 'search', 'old'),
    'replacement': ('new_string', 'new_str', 'newstring', 'new_text', 'replace', 'new'),
    'text': ('content', 'contents', 'file_text'),
    'regex': ('query',),
    'command': ('cmd', 'script'),
}

# Tool names models carry over from other harnesses: name -> (tool, fixed args, renames).
_FILE_OPS_ALIASES = {
    'read': 'read', 'read_file': 'read', 'readfile': 'read', 'view': 'read', 'cat': 'read', 'open_file': 'read',
    'write': 'write', 'write_to_file': 'write', 'create_file': 'write',
    'edit': 'edit', 'edit_file': 'edit', 'str_replace': 'edit', 'replace_in_file': 'edit', 'multiedit': 'edit',
    'grep': 'grep', 'search_files': 'grep', 'file_search': 'glob', 'find_files': 'glob',
    'glob': 'glob', 'ls': 'list', 'list': 'list', 'list_files': 'list', 'list_dir': 'list', 'list_directory': 'list',
}
_SHELL_ALIASES = {'bash', 'shell', 'sh', 'powershell', 'pwsh', 'cmd', 'terminal', 'run_shell',
                  'execute_command', 'run_terminal_cmd', 'exec', 'run_shell_command'}


class Repair:
    __slots__ = ('name', 'args', 'notes', 'trivial')

    def __init__(self, name, args, notes, trivial=False):
        self.name, self.args, self.notes, self.trivial = name, args, notes, trivial


def _key(name):
    return re.sub(r'[\s_\-]', '', str(name)).casefold()


def _parameters(schemas):
    return {item['function']['name']: item['function'].get('parameters') or {} for item in schemas
            if isinstance(item, dict) and isinstance(item.get('function'), dict)}


def _properties(schema):
    found = dict(schema.get('properties') or {})
    for keyword in ('anyOf', 'oneOf', 'allOf'):
        for branch in schema.get(keyword) or []:
            if isinstance(branch, dict):
                for name, spec in (branch.get('properties') or {}).items():
                    if isinstance(spec, dict) and (name not in found or not found[name].get('type')):
                        found[name] = {**spec, **found.get(name, {})} if name in found else spec
    return found


def _types(spec):
    kind = spec.get('type')
    if isinstance(kind, list):
        return set(kind)
    return {kind} if kind else set()


def _decode(text):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def _coerce(value, spec, depth):
    if not isinstance(spec, dict) or depth > _MAX_DEPTH:
        return value
    kinds = _types(spec)
    if isinstance(value, str) and kinds and 'string' not in kinds:
        text = value.strip()
        if 'integer' in kinds and re.fullmatch(r'-?\d+', text):
            return int(text)
        if 'number' in kinds and re.fullmatch(r'-?\d+(\.\d+)?([eE][-+]?\d+)?', text):
            number = float(text)
            return int(number) if number.is_integer() and 'e' not in text.lower() and '.' not in text else number
        if 'boolean' in kinds and text.lower() in {'true', 'false'}:
            return text.lower() == 'true'
        if 'array' in kinds:
            decoded = _decode(text) if text.startswith('[') else None
            if isinstance(decoded, list):
                return _coerce(decoded, spec, depth + 1)
            items = spec.get('items') or {}
            if 'string' in _types(items) and text:
                return [value]
        if 'object' in kinds and text.startswith('{'):
            decoded = _decode(text)
            if isinstance(decoded, dict):
                return _coerce(decoded, spec, depth + 1)
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool) and kinds == {'string'}:
        return str(value)
    if isinstance(value, str) and isinstance(spec.get('enum'), list) and value not in spec['enum']:
        options = [option for option in spec['enum'] if isinstance(option, str) and option.casefold() == value.casefold()]
        if len(options) == 1:
            return options[0]
    if isinstance(value, list) and isinstance(spec.get('items'), dict):
        return [_coerce(item, spec['items'], depth + 1) for item in value]
    if isinstance(value, dict) and ('object' in kinds or spec.get('properties')):
        return _repair_object(value, spec, depth + 1, [])
    return value


def _rename(args, properties, notes):
    if not properties:
        return args
    present = set(args)
    by_key = {}
    for name in properties:
        by_key.setdefault(_key(name), []).append(name)
    renamed = {}
    for original in list(args):
        if original in properties:
            continue
        target = None
        candidates = [name for name in by_key.get(_key(original), []) if name not in present]
        if len(candidates) == 1:
            target = candidates[0]
        else:
            for name, synonyms in _PROPERTY_SYNONYMS.items():
                if name in properties and name not in present and _key(original) in {_key(s) for s in synonyms}:
                    target = name
                    break
        if target and target not in renamed.values():
            renamed[original] = target
            present.add(target)
    if not renamed:
        return args
    notes.append('Renamed arguments: ' + ', '.join(f'{old} -> {new}' for old, new in renamed.items())
                 + '. Use these names next time.')
    return {renamed.get(key, key): value for key, value in args.items()}


def _repair_object(args, schema, depth, notes):
    properties = _properties(schema)
    args = _rename(args, properties, notes)
    required = set(schema.get('required') or [])
    repaired = {}
    for key, value in args.items():
        spec = properties.get(key)
        if value is None and spec is not None and key not in required and 'null' not in _types(spec):
            continue
        repaired[key] = _coerce(value, spec, depth) if spec is not None else value
    return repaired


def _alias(name, available):
    """(tool, fixed arguments) another harness's tool name stands for, or None."""
    key = _key(name)
    if key in {_key(alias) for alias in _SHELL_ALIASES} and 'run_command' in available:
        # The shell the model named is the syntax it wrote: bash text fails in PowerShell.
        shells = {'bash': 'bash', 'sh': 'bash', 'powershell': 'powershell', 'pwsh': 'pwsh', 'cmd': 'cmd'}
        shell = shells.get(key)
        if shell == 'bash':
            from tools.run_command import git_bash
            shell = 'bash' if git_bash() else None
        return 'run_command', ({'shell': shell} if shell else {})
    for alias, action in _FILE_OPS_ALIASES.items():
        if key == _key(alias) and 'file_ops' in available:
            return 'file_ops', {'action': action}
    return None


def repair(name, args, schemas):
    """A Repair for this call against the available tool schemas; never raises."""
    try:
        return _repair(name, args, schemas)
    except Exception:
        return Repair(name, args, [])


def _repair(name, args, schemas):
    available = _parameters(schemas)
    notes = []
    if isinstance(args, str):
        decoded = _decode(args.strip()) if args.strip().startswith('{') else None
        if isinstance(decoded, dict):
            args = decoded
    if not isinstance(args, dict):
        return Repair(name, args, notes)
    args = copy.deepcopy(args)
    if name not in available:
        same = [tool for tool in available if _key(tool) == _key(name)]
        alias = None if same else _alias(name, available)
        if len(same) == 1:
            notes.append(f'There is no "{name}" tool; this ran as "{same[0]}". Call "{same[0]}" next time.')
            name = same[0]
        elif alias:
            target, fixed = alias
            action = fixed.get('action')
            if target == 'file_ops':
                if action == 'grep' and 'regex' not in args and 'pattern' in args:
                    args['regex'] = args.pop('pattern')
                if action in {'glob', 'list', 'grep'}:
                    args.setdefault('path', args.pop('directory', '.') if 'directory' in args else '.')
            args = {**fixed, **{key: value for key, value in args.items() if key not in fixed}}
            how = f'"{target}" with action="{action}"' if action else f'"{target}"'
            notes.append(f'There is no "{name}" tool; this ran as {how}. Call {how} next time.')
            name = target
        else:
            return Repair(name, args, notes)
    schema = available[name]
    args = _unwrap_arguments(args, schema, notes)
    if name == 'run_command':
        args = _spilled_argv(args, schema, notes)
    if name == 'file_ops' and 'action' not in args:
        args = _infer_read(args, notes)
    if name == 'file_ops' and str(args.get('action', '')).lower() == 'read':
        # Several files: paths=[...] relative to path. Models also send the list as path.
        if isinstance(args.get('path'), list) and 'paths' not in args:
            args['paths'], args['path'] = args['path'], '.'
            notes.append('Several files go in paths=[...] with path="." (the project); this ran that way.')
        elif 'paths' in args and not args.get('path'):
            args['path'] = '.'
    if name == 'file_ops' and str(args.get('action', '')).lower() == 'edit':
        args = _edit_paths(args, notes)
        args = _hoist_revision(args, notes)
    if schema.get('type', 'object') == 'object':
        args = _repair_object(args, schema, 0, notes)
    if name == 'file_ops' and isinstance(args.get('context_lines'), int) and not isinstance(args['context_lines'], bool):
        top = ((schema.get('properties') or {}).get('context_lines') or {}).get('maximum')
        if isinstance(top, int) and args['context_lines'] > top:
            args['context_lines'] = top
            notes.append(f'context_lines is at most {top}; this ran with {top}.')
    if name == 'execute_code' and 'language' not in args and isinstance(args.get('code'), str) and args['code'].strip():
        # Worth a note: the choice decides which interpreter runs the text.
        language = _infer_language(args['code'])
        args['language'] = language
        notes.append(f'language was missing; this ran as "{language}". Pass language="{language}" next time.')
    return Repair(name, args, notes, trivial=not notes)


def _property_names(schema):
    names = set((schema.get('properties') or {}))
    for branch in schema.get('anyOf', []) + schema.get('oneOf', []):
        names |= set(branch.get('properties') or {})
    return names


def _unwrap_arguments(args, schema, notes):
    """{"arguments": {...real args...}} (sometimes beside a few real ones): unwrap it."""
    properties = _property_names(schema)
    wrappers = [key for key in ('arguments', 'args', 'input', 'parameters')
                if key in args and key not in properties and isinstance(args[key], dict)]
    if len(wrappers) != 1:
        return args
    inner = args[wrappers[0]]
    rest = {key: value for key, value in args.items() if key != wrappers[0]}
    if any(key in inner and inner[key] != value for key, value in rest.items()):
        return args
    notes.append(f'Arguments go at the top level, not inside "{wrappers[0]}"; this ran that way.')
    return {**inner, **rest}


def _spilled_argv(args, schema, notes):
    """argv sent as one JSON string that also swallowed the other arguments, e.g.
    argv=['["./wren", "run"], "cwd": "/p", "timeout": 40}']. All 4 real cases failed with
    FileNotFoundError: '["./wren"...'. Recover the array and the arguments it swallowed."""
    argv = args.get('argv')
    text = argv[0] if isinstance(argv, list) and len(argv) == 1 and isinstance(argv[0], str) else argv
    if not isinstance(text, str) or not text.strip().startswith('['):
        return args
    text = text.strip()
    recovered = None
    for candidate in (text, text.rstrip(' ,'), text.rstrip(' ,}') ):
        value = _decode(candidate)
        if isinstance(value, list):
            recovered = {'argv': value}
            break
    if recovered is None:
        value = _decode('{"argv": ' + text + ('' if text.rstrip().endswith('}') else '}'))
        if isinstance(value, dict):
            recovered = value
    if not recovered or not isinstance(recovered.get('argv'), list) or not recovered['argv'] or not all(
            isinstance(item, str) and item for item in recovered['argv']):
        return args
    properties = _property_names(schema)
    extra = {key: value for key, value in recovered.items() if key != 'argv'}
    if any(key not in properties or (key in args and args[key] != value) for key, value in extra.items()):
        return args
    fixed = {**args, **extra, 'argv': recovered['argv']}
    if extra:
        notes.append('argv must be an array of strings, with cwd/timeout/expect as separate arguments; '
                     'this ran that way.')
    elif argv != recovered['argv']:
        notes.append('argv must be an array of strings, not one JSON text; this ran that way.')
    return fixed


_READ_ONLY_KEYS = {'paths', 'start_line', 'end_line', 'numbered', 'max_chars', 'offset', 'symbol'}
_CHANGE_KEYS = {'text', 'find', 'replacement', 'edits', 'files', 'lines', 'destination', 'overwrite', 'regex', 'pattern'}


def _infer_read(args, notes):
    """file_ops without action but with read-only arguments (paths, start_line...) is a read."""
    if args.keys() & _READ_ONLY_KEYS and not args.keys() & _CHANGE_KEYS:
        notes.append('action was missing; this ran as action="read". Pass action next time.')
        return {**args, 'action': 'read'}
    return args


def _hoist_revision(args, notes):
    """expected_revision inside edit entries that name no file belongs at the top level."""
    edits = args.get('edits')
    if not isinstance(edits, list) or not edits or not all(isinstance(entry, dict) for entry in edits):
        return args
    revisions = {entry['expected_revision'] for entry in edits if 'expected_revision' in entry}
    if not revisions or any('path' in entry for entry in edits):
        return args
    top = args.get('expected_revision')
    if len(revisions) > 1 or (top is not None and {top} != revisions):
        return args
    notes.append('expected_revision goes at the top level, not inside each edit; this ran that way.')
    return {**args, 'expected_revision': next(iter(revisions)),
            'edits': [{key: value for key, value in entry.items() if key != 'expected_revision'} for entry in edits]}


def _edit_paths(args, notes):
    """Edits that name their own file: file_ops edits=[{path, find, replacement}, ...].

    Models reach for this shape to change several files at once, and the schema refused it
    every time ("Missing required arguments: path", "'path' was unexpected"). path and
    expected_revision move out of each entry: one file becomes a plain edit of that file,
    several become the files=[{path, edits}] batch, each file still checked on its own.
    """
    edits = args.get('edits')
    if (not isinstance(edits, list) or not edits or 'files' in args
            or not any(isinstance(entry, dict) and 'path' in entry for entry in edits)):
        return args
    base = args.get('path')
    groups = {}
    for entry in edits:
        if not isinstance(entry, dict):
            return args
        target = entry.get('path', base)
        if not isinstance(target, str) or not target.strip():
            return args
        group = groups.setdefault(target, {'edits': [], 'revisions': set()})
        group['edits'].append({key: value for key, value in entry.items() if key not in {'path', 'expected_revision'}})
        if isinstance(entry.get('expected_revision'), str):
            group['revisions'].add(entry['expected_revision'])
    if any(len(group['revisions']) > 1 for group in groups.values()):
        return args  # Two revisions for one file: nothing safe to choose.
    rest = {key: value for key, value in args.items() if key not in {'edits', 'path', 'expected_revision'}}
    if len(groups) == 1 and not (isinstance(base, str) and base.strip()):
        (target, group), = groups.items()
        fixed = {**rest, 'path': target, 'edits': group['edits']}
        revision = next(iter(group['revisions']), args.get('expected_revision'))
        if revision:
            fixed['expected_revision'] = revision
        notes.append('Edits for one file go in path=<file> with edits=[{find, replacement}]; this ran that way.')
        return fixed
    files = []
    for target, group in groups.items():
        item = {'path': target, 'edits': group['edits']}
        if group['revisions']:
            item['expected_revision'] = next(iter(group['revisions']))
        files.append(item)
    notes.append('Edits that name their own file go in files=[{path, edits: [...]}] (path is the folder they '
                 'are relative to); this ran that way.')
    return {**rest, 'path': base if isinstance(base, str) and base.strip() else '.', 'files': files}


def _infer_language(code):
    """python only for code that parses AND does something Python-only: a statement or a call.

    Shell lines often parse as Python by accident (ls -la is a subtraction, dir /b a
    division, pwd a bare name) but then do nothing, so those count as shell.
    """
    try:
        tree = ast.parse(code.strip())
    except SyntaxError:
        return 'shell'
    if (any(not isinstance(node, ast.Expr) for node in tree.body)
            or any(isinstance(node, ast.Call) for node in ast.walk(tree))):
        return 'python'
    return 'shell'
