"""Ranked repository map: the definitions that matter most, within a character budget.

Aider's repo map (tree-sitter tags ranked by PageRank over a definition/reference
graph), without a native dependency: Python definitions come from `ast`, other
languages from definition regexes, references from identifier counts.

Delivered as a tool result, so it is appended to the history and never re-ranked in
place: the prompt prefix llama.cpp cached stays valid. Aider puts its map before the
chat and re-ranks it per message, which a local model pays for by re-reading the
prompt. Tags are cached per file by (mtime_ns, size), so a second map of an unchanged
tree only re-ranks.

A tool of its own, loaded on demand, not a file_ops action: the always-loaded tool
header has no room to spare at a 4096-token context (tests/test_context_continuity.py).
"""
import ast
from collections import Counter, defaultdict
import math
import os
from pathlib import Path
import re
import threading
import time

from tools import execution_control
from tools.repository_search import _paths
from tools import toolkit_support

SCHEMA = {'type': 'function', 'function': {
    'name': 'repo_map',
    'description': ("Ranked outline of a folder's code: the most-used definitions first (signature line and "
                    'line number), within max_chars. Use at the start of work on unfamiliar code.'),
    'parameters': {'type': 'object', 'properties': {
        'path': {'type': 'string', 'description': 'Folder to map; "." is the project.'},
        'focus': {'type': 'array', 'maxItems': 20, 'items': {'type': 'string'},
                  'description': 'Files or names the task is about; ranks what they use first.'},
        'max_chars': {'type': 'integer', 'minimum': 500, 'maximum': 16000, 'description': 'Default 6000.'}},
        'required': ['path'], 'additionalProperties': False}}}

DEFAULT_CHARS = 6000
MAX_CHARS = 16000
MAX_FILES = 4000
MAX_FILE_BYTES = 600_000
MAX_FOCUS = 20
TIME_LIMIT = 15
MAX_LINE = 120
IMPORT_WEIGHT = 10.0
_CACHE_LIMIT = 20_000

# References are calls (`name(`) and capitalised names (classes, types), as Aider's tree-sitter
# queries count them: bare lower-case names are mostly local variables and attribute reads.
_REFERENCE = re.compile(r'\b(?:([A-Za-z_$][\w$]*)\s*\(|([A-Z][\w$]*))')
_JS = (r'^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)',
       r'^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)',
       r'^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*(?::[^=]+)?=>',
       r'^\s*(?:export\s+)?(?:declare\s+)?(?:interface|type|enum)\s+([A-Za-z_$][\w$]*)',
       r'^\s+(?:public\s+|private\s+|protected\s+|static\s+|async\s+|get\s+|set\s+)*(?!(?:if|for|while|switch|catch|function|return)\b)([A-Za-z_$][\w$]*)\s*\([^)]*\)\s*(?::[^{]+)?\{\s*$')
_PATTERNS = {
    'js': _JS,
    'go': (r'^func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)', r'^type\s+([A-Za-z_]\w*)'),
    'rust': (r'^\s*(?:pub(?:\([^)]*\))?\s+)?(?:const\s+)?(?:async\s+)?(?:unsafe\s+)?fn\s+([A-Za-z_]\w*)',
             r'^\s*(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum|trait|type|mod|union)\s+([A-Za-z_]\w*)'),
    'jvm': (r'^\s*(?:(?:public|private|protected|internal|static|abstract|final|sealed|partial|open|data)\s+)*(?:class|interface|enum|record|struct|object)\s+([A-Za-z_]\w*)',
            r'^\s*(?:(?:public|private|protected|internal|static|abstract|final|override|virtual|async|synchronized)\s+)+[\w<>\[\],.?\s]*?\s([A-Za-z_]\w*)\s*\(',
            r'^\s*(?:(?:private|public|internal|override|suspend)\s+)*fun\s+(?:<[^>]*>\s*)?(?:[\w.]+\.)?([A-Za-z_]\w*)'),
    'ruby': (r'^\s*(?:def|class|module)\s+(?:self\.)?([A-Za-z_][\w?!]*)',),
    'php': (r'^\s*(?:(?:public|private|protected|static|abstract|final)\s+)*function\s+([A-Za-z_]\w*)',
            r'^\s*(?:(?:abstract|final)\s+)?(?:class|interface|trait|enum)\s+([A-Za-z_]\w*)'),
}
_LANGUAGES = {'.py': 'python', '.pyw': 'python',
              '.js': 'js', '.mjs': 'js', '.cjs': 'js', '.jsx': 'js', '.ts': 'js', '.tsx': 'js', '.mts': 'js',
              '.go': 'go', '.rs': 'rust', '.java': 'jvm', '.cs': 'jvm', '.kt': 'jvm', '.kts': 'jvm',
              '.scala': 'jvm', '.rb': 'ruby', '.php': 'php'}
_JS_IMPORT = re.compile(r'''(?:\bfrom\s*|\bimport\s*\(?\s*|\brequire\s*\(\s*)["'](\.{1,2}/[^"']+)["']''')
_COMPILED = {lang: [re.compile(p) for p in patterns] for lang, patterns in _PATTERNS.items()}
_KEYWORDS = frozenset(('self', 'cls', 'this', 'None', 'True', 'False', 'null', 'true', 'false', 'return',
                       'def', 'class', 'function', 'const', 'let', 'var', 'import', 'from', 'export', 'new',
                       'for', 'while', 'if', 'else', 'elif', 'try', 'except', 'catch', 'finally', 'with',
                       'async', 'await', 'yield', 'pass', 'raise', 'throw', 'public', 'private', 'static',
                       'void', 'int', 'str', 'string', 'bool', 'dict', 'list', 'func', 'type', 'struct',
                       'impl', 'pub', 'use', 'mod', 'and', 'not', 'the', 'end', 'lambda', 'print', 'len'))

_cache = {}
_cache_lock = threading.Lock()


def _line(lines, number):
    text = lines[number - 1].rstrip() if 0 < number <= len(lines) else ''
    indent = len(text) - len(text.lstrip())
    text = ' ' * min(indent, 8) + text.strip()
    return text if len(text) <= MAX_LINE else text[:MAX_LINE - 1] + '…'


def _python_definitions(source, lines, imports):
    tree = ast.parse(source)
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = '.' * node.level + (node.module or '')
            imports.append(base)
            imports.extend(f'{base}.{alias.name}' if node.module else f'{base}{alias.name}' for alias in node.names)

    def visit(node):  # Module level and class bodies; nested helper functions are noise.
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                found.append((child.name, child.lineno, _line(lines, child.lineno)))
                if isinstance(child, ast.ClassDef):
                    visit(child)
    visit(tree)
    return found


def _regex_definitions(language, lines):
    found = []
    for number, text in enumerate(lines, 1):
        for pattern in _COMPILED[language]:
            match = pattern.match(text)
            if match and match.group(1) not in _KEYWORDS:
                found.append((match.group(1), number, _line(lines, number)))
                break
    return found


def tags(path):
    """(definitions, identifier counts) of one source file; cached by (mtime_ns, size)."""
    language = _LANGUAGES.get(path.suffix.lower())
    if language is None:
        return None
    try:
        stat = path.stat()
    except OSError:
        return None
    if stat.st_size > MAX_FILE_BYTES:
        return None
    key = (os.path.normcase(str(path)), stat.st_mtime_ns, stat.st_size)
    with _cache_lock:
        hit = _cache.get(key[0])
        if hit and hit[0] == key:
            return hit[1]
    source = path.read_bytes().decode('utf-8', errors='replace')
    lines = source.splitlines()
    imports = []
    try:
        definitions = (_python_definitions(source, lines, imports) if language == 'python'
                       else _regex_definitions(language, lines))
    except (SyntaxError, ValueError, RecursionError):
        definitions = _regex_definitions('ruby', lines) if language == 'python' else []
    if language == 'js':
        imports.extend(_JS_IMPORT.findall(source))
    references = Counter(call or capital for call, capital in _REFERENCE.findall(source))
    for name in [name for name in references if len(name) < 3 or name in _KEYWORDS]:
        del references[name]
    value = (definitions, references, tuple(imports))
    with _cache_lock:
        if len(_cache) >= _CACHE_LIMIT:
            _cache.clear()
        _cache[key[0]] = (key, value)
    return value


def _weight(name, focus_names, defined_in):
    weight = 1.0
    if name in focus_names:
        weight *= 10
    descriptive = ('_' in name.strip('_') and any(c.isalpha() for c in name)) or (
        any(c.isupper() for c in name[1:]) and any(c.islower() for c in name))
    if descriptive and len(name) >= 8:
        weight *= 10
    if name.startswith('_'):
        weight *= 0.1
    if defined_in > 5:  # Common names (run, get, __init__) say little about structure.
        weight *= 0.1
    return weight


def _pagerank(nodes, edges, personalization, damping=0.85, rounds=60):
    total = sum(personalization.values())
    base = {node: personalization.get(node, 0.0) / total for node in nodes}
    out_weight = defaultdict(float)
    for (source, _), weight in edges.items():
        out_weight[source] += weight
    rank = dict(base)
    for _ in range(rounds):
        dangling = sum(rank[node] for node in nodes if not out_weight[node])
        new = {node: (1 - damping) * base[node] + damping * dangling * base[node] for node in nodes}
        for (source, target), weight in edges.items():
            new[target] += damping * rank[source] * weight / out_weight[source]
        if sum(abs(new[node] - rank[node]) for node in nodes) < 1e-9:
            return new
        rank = new
    return rank


def _module_index(files):
    """Import key -> files: 'a/b' for a/b.py and a/b/__init__.py, and every shorter suffix."""
    index = defaultdict(set)
    for rel in files:
        stem = rel.rsplit('.', 1)[0]
        if stem.endswith('/__init__') or stem == '__init__':
            stem = stem[:-len('/__init__')] if '/' in stem else ''
        parts = stem.split('/') if stem else []
        for start in range(len(parts)):
            index['/'.join(parts[start:])].add(rel)
    return index


def _resolve(rel, name, index, files):
    """Files an import names, or () when it is outside the mapped folder or ambiguous."""
    folder = rel.rsplit('/', 1)[0] if '/' in rel else ''
    if name.startswith(('./', '../')):  # JavaScript relative import
        parts = [p for p in folder.split('/') if p]
        for part in name.split('/'):
            if part == '..':
                if not parts:
                    return ()
                parts.pop()
            elif part not in ('.', ''):
                parts.append(part)
        target = '/'.join(parts)
        stem = target.rsplit('.', 1)[0] if '.' in target.rsplit('/', 1)[-1] else target
        for candidate in (target, stem + '.js', stem + '.ts', stem + '.tsx', stem + '.jsx', stem + '.mjs',
                          target + '/index.js', target + '/index.ts'):
            if candidate in files:
                return (candidate,)
        return ()
    level = len(name) - len(name.lstrip('.'))
    dotted = name[level:].replace('.', '/')
    if level:  # Python relative import: from the file's own package upward.
        parts = [p for p in folder.split('/') if p]
        if level - 1 > len(parts):
            return ()
        base = '/'.join(parts[:len(parts) - (level - 1)])
        key = '/'.join(p for p in (base, dotted) if p)
        found = {f for f in index.get(key, ()) if f.rsplit('.', 1)[0] in (key, key + '/__init__')}
        return tuple(sorted(found))
    found = index.get(dotted, ())
    return tuple(sorted(found)) if 0 < len(found) <= 2 else ()


def rank(files, focus=()):
    """Definitions sorted most important first: [(score, relative path, line, text)].

    files maps a relative path to (definitions, identifier counts, imports). A file's
    rank flows along its references; definition scores are the rank that reaches them.
    """
    focus = {str(item) for item in focus}
    focus_files = {rel for rel in files if rel in focus or Path(rel).name in focus}
    focus_names = focus - {item for item in focus if any(rel == item or Path(rel).name == item for rel in files)}
    defined = defaultdict(set)
    names_in = {}
    for rel, (definitions, _, _) in files.items():
        names_in[rel] = {name for name, _, _ in definitions}
        for name in names_in[rel]:
            defined[name].add(rel)
    # Identifier counts include local variables (a `text` everywhere), which tree-sitter
    # references would not; inverse document frequency discounts names most files use.
    document_frequency = Counter()
    for _, references, _ in files.values():
        document_frequency.update(name for name in references if name in defined)
    total_files = len(files)
    index = _module_index(files)
    via = defaultdict(lambda: defaultdict(float))  # (source, target) -> name -> weight
    for rel, (_, references, imports) in files.items():
        boost = 50.0 if rel in focus_files else 1.0
        imported = set()
        for name in imports:
            imported.update(target for target in _resolve(rel, name, index, files) if target != rel)
        for target in imported:
            # An import disambiguates: `store.get` after importing workspace_store means its get.
            used = [(name, count) for name, count in references.items() if name in names_in[target]]
            if used:
                for name, count in used:
                    via[(rel, target)][name] += IMPORT_WEIGHT * boost * math.sqrt(count) / len(used) ** 0.5
            else:
                via[(rel, target)][None] += IMPORT_WEIGHT * boost
        for name, count in references.items():
            definers = defined.get(name)
            if not definers or rel in definers:
                continue  # Unknown, or the file's own (a local `_norm` is not another file's).
            rarity = math.log((total_files + 1) / (document_frequency[name] + 1))
            if rarity <= 0:
                continue
            weight = (_weight(name, focus_names, len(definers)) * math.sqrt(count) * rarity ** 2
                      / len(definers)) * boost
            for definer in definers:
                via[(rel, definer)][name] += weight
    edges = {pair: sum(names.values()) for pair, names in via.items()}
    nodes = sorted(files)
    # With a focus, every random jump lands on it (networkx's pagerank, which Aider uses, gives
    # files missing from the personalization zero), so rank stays in its neighbourhood.
    anchors = set(focus_files)
    for name in focus_names:
        anchors.update(defined.get(name, ()))
    personalization = {node: (1.0 if not anchors or node in anchors else 0.0) for node in nodes}
    ranks = _pagerank(nodes, edges, personalization)
    out_weight = defaultdict(float)
    for (source, _), weight in edges.items():
        out_weight[source] += weight
    scores = defaultdict(float)
    for (source, target), names in via.items():
        for name, weight in names.items():
            if name is not None:
                scores[(target, name)] += ranks[source] * weight / out_weight[source]
    ranked = []
    for rel, (definitions, _, _) in files.items():
        for name, number, text in definitions:
            # Unreferenced definitions still rank by their file, far below referenced ones.
            score = scores.get((rel, name), 0.0) + ranks[rel] * 1e-3
            if name in focus_names:
                score += 1.0
            ranked.append((score, rel, number, text))
    ranked.sort(key=lambda item: (-item[0], item[1], item[2]))
    return ranked


def render(selected):
    by_file = defaultdict(list)
    for _, rel, number, text in selected:
        by_file[rel].append((number, text))
    blocks = []
    for rel in sorted(by_file):
        rows = sorted(set(by_file[rel]))
        width = len(str(rows[-1][0]))
        blocks.append(rel + '\n' + '\n'.join(f'{number:>{width}}| {text}' for number, text in rows))
    return '\n'.join(blocks)


def build(root, focus=(), max_chars=DEFAULT_CHARS):
    """The map of a folder: ranked definitions rendered within max_chars."""
    root = Path(root)
    if not root.is_dir():
        raise NotADirectoryError(f'{root} is not a folder; map a project folder')
    if type(max_chars) is not int or not 500 <= max_chars <= MAX_CHARS:
        raise ValueError(f'max_chars for a map must be an integer from 500 to {MAX_CHARS}')
    focus = [str(item).replace('\\', '/').strip() for item in (focus or []) if str(item).strip()][:MAX_FOCUS]
    started = time.monotonic()
    state = {'deadline': started + TIME_LIMIT, 'reason': None}
    errors, files, skipped = [], {}, 0
    incomplete = None
    for path in _paths(root, {'pattern': '*', 'recursive': True}, errors, state):
        if path.suffix.lower() not in _LANGUAGES:
            continue
        if len(files) >= MAX_FILES:
            incomplete = f'Stopped at {MAX_FILES} source files; map a subfolder.'
            break
        try:
            found = tags(path)
        except OSError:
            found = None
        if found is None:
            skipped += 1
            continue
        if found[0] or found[1] or found[2]:
            files[path.relative_to(root).as_posix()] = found
        execution_control.check()
    incomplete = incomplete or state['reason']
    ranked = rank(files, focus)
    low, high, best = 0, len(ranked), ''
    shown = 0
    while low <= high:  # The most definitions whose rendering fits the budget.
        middle = (low + high) // 2
        text = render(ranked[:middle])
        if len(text) <= max_chars:
            best, shown, low = text, middle, middle + 1
        else:
            high = middle - 1
    result = {'map': best, 'shown_definitions': shown, 'total_definitions': len(ranked),
              'source_files': len(files)}
    if shown < len(ranked):
        result['note'] = ('Most-referenced definitions first; raise max_chars, pass focus=[files or names] '
                          'or map a subfolder for more.')
    if incomplete:
        result['incomplete'] = incomplete
    if skipped:
        result['skipped_files'] = skipped
    return result


def run(args):
    return toolkit_support.result(build(toolkit_support.path_arg(args), args.get('focus') or (),
                                        args.get('max_chars', DEFAULT_CHARS)))
