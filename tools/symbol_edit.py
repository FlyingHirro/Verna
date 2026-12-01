"""Address an edit by line range or Python symbol, so the model never copies old text back.

Pure functions over decoded text; file_editing does the I/O, revision checks and
commit. Lines are numbered exactly as file_ops reads number them: CRLF, CR and
LF each end a line, and a final line break does not start an extra empty line.

- ``lines=[first, last]`` (1-based, inclusive) replaces those whole lines;
  ``[n, n-1]`` inserts before line n; an empty replacement deletes them.
- ``symbol='Cls.method'`` replaces a function/class definition found with ``ast``,
  decorators included, and re-indents a replacement sent dedented.

A batch resolves every entry against the original text and applies the ranges
bottom-up, so earlier line numbers stay valid. Replaced lines keep their own
line endings (the CRLF/mixed rules of edit_matching.apply_edit).
"""
import ast
from collections import Counter
import difflib
import io
import re
import tokenize

from tools.text_reader import numbered_line

_EOL = re.compile(r'\r\n|\r|\n')
PYTHON_SUFFIXES = {'.py', '.pyi'}
CONTEXT_LINES = 3
MAX_WINDOW_LINES = 40
MAX_LISTED_SYMBOLS = 60
TAB_WIDTH = 4


# -- lines ------------------------------------------------------------------

def split_lines(text):
    """[(content, ending)] for every line, as reads number them."""
    lines, position = [], 0
    for found in _EOL.finditer(text):
        lines.append((text[position:found.start()], found.group()))
        position = found.end()
    if position < len(text):
        lines.append((text[position:], ''))
    return lines


def join_lines(lines):
    return ''.join(content + ending for content, ending in lines)


def _file_ending(lines):
    used = [ending for _, ending in lines if ending]
    return Counter(used).most_common(1)[0][0] if used else '\n'


def numbered(lines, windows):
    """Current lines for each (first, last) window, clipped, merged and numbered."""
    spans = []
    for first, last in sorted(windows):
        first, last = max(1, first), min(len(lines), last)
        if first > last:
            continue
        if spans and first <= spans[-1][1] + 1:
            spans[-1][1] = max(spans[-1][1], last)
        else:
            spans.append([first, last])
    if not spans:
        return ''
    width = max(4, len(str(spans[-1][1])))
    out = []
    for first, last in spans:
        if out:
            out.append('...')
        shown = list(range(first, last + 1))
        if len(shown) > MAX_WINDOW_LINES:
            half = MAX_WINDOW_LINES // 2
            shown = shown[:half] + [None] + shown[-half:]
        out.extend('...' if n is None else numbered_line(n, lines[n - 1][0], width) for n in shown)
    return '\n'.join(out)


def context_windows(specs):
    """(first-3, last+3) for every well-formed [first, last] spec."""
    return [(spec[0] - CONTEXT_LINES, spec[1] + CONTEXT_LINES) for spec in specs
            if isinstance(spec, list) and len(spec) == 2 and all(type(v) is int for v in spec)]


def parse_range(spec, count, number):
    if not isinstance(spec, list) or len(spec) != 2 or any(type(value) is not int for value in spec):
        raise ValueError(f'Edit {number}: lines must be [first, last] as 1-based integers; file unchanged')
    first, last = spec
    if first < 1 or last < first - 1 or last > count or first > count + 1:
        raise ValueError(f'Edit {number}: lines {spec} are outside the file ({count} line{"" if count == 1 else "s"}); '
                         'use [n, n-1] to insert before line n. File unchanged.')
    return first, last


def _replace(lines, first, last, replacement, file_ending):
    """Replace lines first..last in place (last == first-1 inserts before first)."""
    old = lines[first - 1:last]
    if replacement == '':
        if not old:
            return
        # Keep a file that ended without a line break that way.
        if last == len(lines) and old[-1][1] == '' and first > 1:
            lines[first - 2] = (lines[first - 2][0], '')
        del lines[first - 1:last]
        return
    replacement = replacement.replace('\r\n', '\n')
    parts = (replacement[:-1] if replacement.endswith('\n') else replacement).split('\n')
    # Inner breaks reuse the replaced lines' own endings in order; the last line
    # keeps the ending of the last replaced line, so the next line is untouched.
    region = [ending for _, ending in old[:-1]]
    fallback = Counter(ending for _, ending in old if ending).most_common(1)
    fallback = fallback[0][0] if fallback else file_ending
    if old:
        trailing = old[-1][1]
    elif first == len(lines) + 1 and lines and lines[-1][1] == '':
        lines[-1] = (lines[-1][0], file_ending)  # Appending after a final line without a break.
        trailing = ''
    else:
        trailing = file_ending
    endings = [region[k] if k < len(region) else fallback for k in range(len(parts) - 1)] + [trailing]
    lines[first - 1:last] = list(zip(parts, endings))


def apply_ranges(lines, ranges):
    """Apply (first, last, replacement, number) ranges bottom-up; all refer to the original lines."""
    ordered = sorted(ranges, key=lambda item: (item[0], item[1]))
    for before, after in zip(ordered, ordered[1:]):
        same_insert = before[:2] == after[:2] and before[1] == before[0] - 1
        if after[0] <= before[1] or same_insert:
            raise ValueError(f'Edits {before[3]} and {after[3]} overlap (lines {list(before[:2])} and '
                             f'{list(after[:2])}); merge them into one entry. File unchanged.')
    file_ending = _file_ending(lines)
    lines = list(lines)
    for first, last, replacement, _ in reversed(ordered):
        _replace(lines, first, last, replacement, file_ending)
    return join_lines(lines)


# -- python symbols -----------------------------------------------------------

def python_symbols(source):
    """[(qualified_name, first_line, last_line)]: functions, classes, methods, nested classes.

    The span starts at the first decorator. Definitions under module/class-level
    if/try/with/for/while blocks count at that level.
    """
    found = []

    def visit(body, prefix):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = prefix + node.name
                found.append((name, min([node.lineno] + [d.lineno for d in node.decorator_list]), node.end_lineno))
                if isinstance(node, ast.ClassDef):
                    visit(node.body, name + '.')
                continue
            for field in ('body', 'orelse', 'finalbody'):
                child = getattr(node, field, None)
                if isinstance(child, list):
                    visit(child, prefix)
            for handler in getattr(node, 'handlers', None) or ():
                visit(handler.body, prefix)

    visit(ast.parse(source).body, '')
    return found


def locate_symbol(symbols, symbol, fresh_revision=None):
    """(first_line, last_line) of the one definition named symbol, else a ValueError naming candidates."""
    matches = [item for item in symbols if item[0] == symbol]
    if len(matches) == 1:
        return matches[0][1], matches[0][2]
    if matches:
        spans = ', '.join(f'{name} (lines {first}-{last})' for name, first, last in matches)
        how = (f'lines=[first, last] with expected_revision={fresh_revision()}' if fresh_revision
               else 'lines=[first, last] after a numbered read')
        raise ValueError(f'Symbol {symbol!r} is ambiguous: {spans}. Use {how} instead. File unchanged.')
    names = list(dict.fromkeys(name for name, _, _ in symbols))
    tail = symbol.rsplit('.', 1)[-1]
    close = [name for name in names if name.rsplit('.', 1)[-1] == tail]
    close = list(dict.fromkeys(close + difflib.get_close_matches(symbol, names, n=3, cutoff=0.6)))[:5]
    listed = names[:MAX_LISTED_SYMBOLS]
    message = f'Unknown symbol {symbol!r}.'
    if close:
        message += ' Did you mean ' + ' or '.join(close) + '?'
    message += (' Symbols in this file: ' + (', '.join(listed) or 'none')
                + (f' (+{len(names) - len(listed)} more)' if len(names) > len(listed) else '') + '. File unchanged.')
    raise ValueError(message)


def _indent(line):
    return line[:len(line) - len(line.lstrip(' \t'))]


def _width(indent):
    return len(indent.expandtabs(TAB_WIDTH))


def _layout(text):
    """(rows inside multi-line strings, row where the def/class header ends), 1-based."""
    protected, header_end, starts = set(), None, []
    seen_keyword = False
    string_starts = {tokenize.FSTRING_START} | ({tokenize.TSTRING_START} if hasattr(tokenize, 'TSTRING_START') else set())
    string_ends = {tokenize.FSTRING_END} | ({tokenize.TSTRING_END} if hasattr(tokenize, 'TSTRING_END') else set())
    try:
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type == tokenize.STRING:
                protected.update(range(token.start[0] + 1, token.end[0] + 1))
            elif token.type in string_starts:
                starts.append(token.start[0])
            elif token.type in string_ends and starts:
                protected.update(range(starts.pop() + 1, token.end[0] + 1))
            elif token.type == tokenize.NAME and token.string in {'def', 'class'} and not starts:
                seen_keyword = True
            elif token.type == tokenize.NEWLINE and seen_keyword and header_end is None:
                header_end = token.start[0]
    except (tokenize.TokenError, SyntaxError):
        pass
    if header_end is None:
        rows = text.split('\n')
        header_end = next((i + 1 for i, row in enumerate(rows)
                           if row.lstrip().startswith(('def ', 'async def ', 'class '))), 1)
    return protected, header_end


def reindent(replacement, indent):
    """Move a whole definition to indent, keeping its relative indentation.

    The first code line (a decorator or the def) sets the base. Lines inside
    multi-line strings are never touched. A replacement whose header lines were
    dedented but whose body already sits at the file's depth gets only the
    header lines moved.
    """
    text = replacement.replace('\r\n', '\n')
    rows = text.split('\n')
    protected, header_end = _layout(text)
    code = [i for i, row in enumerate(rows) if row.strip() and i + 1 not in protected]
    if not code:
        return text
    base = _indent(rows[code[0]])
    if base == indent:
        return text
    body = [_width(_indent(rows[i])) for i in code if i + 1 > header_end]
    header_only = _width(base) < _width(indent) and body and min(body) > _width(indent)
    # Relative indentation is written in the file's style when the target shows it.
    tabs = bool(indent) and ' ' not in indent
    spaces = bool(indent) and '\t' not in indent
    for i in code:
        current = _indent(rows[i])
        if header_only:
            if current == base:
                rows[i] = indent + rows[i][len(current):]
            continue
        relative = (current[len(base):] if current.startswith(base)
                    else ' ' * max(0, _width(current) - _width(base)))
        if tabs:
            relative = '\t' * (_width(relative) // TAB_WIDTH) + ' ' * (_width(relative) % TAB_WIDTH)
        elif spaces:
            relative = ' ' * _width(relative)
        rows[i] = indent + relative + rows[i][len(current):]
    return '\n'.join(rows)


def _check_definition(replacement, number):
    """A body sent alone would silently replace the whole definition; refuse it."""
    code = [row.strip() for row in replacement.split('\n') if row.strip() and not row.strip().startswith('#')]
    if code and not code[0].startswith(('@', 'def ', 'async def ', 'class ')):
        raise ValueError(f'Edit {number}: a symbol replacement is the whole new definition, starting with its '
                         'decorators or def/class line; to change only some lines use lines=[first, last]. '
                         'File unchanged.')


# -- entry point ---------------------------------------------------------------

def apply(text, entries, suffix, fresh_revision=None):
    """New text after the lines/symbol entries, resolved against text and applied bottom-up."""
    lines = split_lines(text)
    symbols = None
    ranges = []
    for number, entry in enumerate(entries, 1):
        replacement = entry.get('replacement')
        if not isinstance(replacement, str):
            raise ValueError(f'Edit {number}: replacement must be a string; file unchanged')
        if 'lines' in entry:
            first, last = parse_range(entry['lines'], len(lines), number)
        else:
            symbol = entry.get('symbol')
            if not isinstance(symbol, str) or not symbol.strip():
                raise ValueError(f'Edit {number}: symbol must be a name such as func or Class.method; file unchanged')
            if suffix.lower() not in PYTHON_SUFFIXES:
                raise ValueError(f'Edit {number}: symbol edits work on .py/.pyi files only; use lines or find. '
                                 'File unchanged.')
            if symbols is None:
                try:
                    # Parsed with LF breaks, so ast line numbers are the read's line numbers.
                    symbols = python_symbols('\n'.join(content for content, _ in lines))
                except SyntaxError as exc:
                    raise ValueError(f'The file does not parse as Python (line {exc.lineno}: {exc.msg}), so symbol '
                                     'edits cannot locate definitions; use find/replacement or lines. '
                                     'File unchanged.') from None
            first, last = locate_symbol(symbols, symbol.strip(), fresh_revision)
            _check_definition(replacement, number)
            replacement = reindent(replacement, _indent(lines[first - 1][0]))
        ranges.append((first, last, replacement, number))
    return apply_ranges(lines, ranges)
