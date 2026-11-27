"""Locate edit targets that a model copied almost, but not exactly, right.

edit_text tries the literal text first. Only when it is absent do relaxed
tiers run, in order of how little they assume:

1. typography           curly quotes, dashes and odd spaces count as their ASCII forms
2. trailing_whitespace  whole lines compare without trailing spaces/tabs
3. indentation          whole lines compare by content with one constant indent
                        shift; the replacement is shifted the same way and written
                        in the file's tab/space style
4. line_numbers         `12: ` / `12|` / `12\t` prefixes pasted from numbered output
                        are removed from find (and replacement), then 1-3 rerun

A relaxed tier succeeds only when its match count equals expected_count, so a
near-copy never lands on an arbitrary one of several candidates. A block whose
relative indentation was flattened is never guessed. When nothing matches,
miss_message explains why: an edit that was already applied, or the closest
numbered lines with the first line that differs.
"""
import bisect
from collections import Counter
import difflib
import re

# Length-preserving: each character maps to exactly one character, so offsets
# in the normalized text are offsets in the original.
_TYPOGRAPHY = str.maketrans({
    '‘': "'", '’': "'", '‚': "'", '‛': "'", '′': "'",
    '“': '"', '”': '"', '„': '"', '‟': '"', '″': '"',
    '‐': '-', '‑': '-', '‒': '-', '–': '-', '—': '-', '―': '-', '−': '-',
    ' ': ' ', ' ': ' ', ' ': ' ', ' ': ' ', ' ': ' ', ' ': ' ', ' ': ' ',
})
_LINE_NUMBER = re.compile(r'^[ \t]*\d{1,7}(?:: ?|\| ?|\t| →|→)')
TAB_WIDTH = 4
HINT_LINES = 12
HINT_LINE_CHARS = 200


def _norm(text):
    return text.translate(_TYPOGRAPHY)


class Match:
    __slots__ = ('spans', 'tier', 'replacements')

    def __init__(self, spans, tier, replacements):
        self.spans, self.tier, self.replacements = spans, tier, replacements

    def apply(self, text):
        for (start, end), replacement in sorted(zip(self.spans, self.replacements), reverse=True):
            text = text[:start] + replacement + text[end:]
        return text


def _literal_spans(text, find):
    spans, start = [], text.find(find)
    while start != -1:
        spans.append((start, start + len(find)))
        start = text.find(find, start + len(find))
    return spans


def _lines(text):
    """(start, end_without_newline, end_with_newline) for every line."""
    found, position = [], 0
    for line in text.splitlines(keepends=True):
        stripped = line.rstrip('\r\n')
        found.append((position, position + len(stripped), position + len(line)))
        position += len(line)
    return found


def _find_lines(find):
    ends_with_newline = find.endswith('\n')
    body = find[:-1] if ends_with_newline else find
    if body.endswith('\r'):
        body = body[:-1]
    return [line.rstrip('\r') for line in body.split('\n')], ends_with_newline


def _indent(line):
    return line[:len(line) - len(line.lstrip(' \t'))]


def _width(indent):
    return len(indent.expandtabs(TAB_WIDTH))


def _window_matches(text, find, compare):
    """Spans of whole-line windows where compare(file_lines, find_lines) holds."""
    wanted, ends_with_newline = _find_lines(find)
    if not any(line.strip() for line in wanted):
        return []
    lines = _lines(text)
    contents = [text[start:end] for start, end, _ in lines]
    # Every tier requires the first non-blank line's content to match, so only
    # windows anchored on such a line are compared.
    anchor = next(offset for offset, line in enumerate(wanted) if line.strip())
    key = _norm(wanted[anchor]).strip()
    normalized = _norm(text)  # length-preserving, so line offsets still apply
    starts = [index - anchor for index, (start, end, _) in enumerate(lines)
              if normalized[start:end].strip() == key]
    found, last_end = [], -1
    for index in starts:
        if index < 0 or index <= last_end or index + len(wanted) > len(lines):
            continue
        verdict = compare(contents[index:index + len(wanted)], wanted)
        if verdict is not None:
            last = lines[index + len(wanted) - 1]
            end = last[2] if ends_with_newline else last[1]
            found.append(((lines[index][0], end), verdict))
            last_end = index + len(wanted) - 1
    return found


def _same_trailing(window, wanted):
    return True if all(_norm(a).rstrip() == _norm(b).rstrip() for a, b in zip(window, wanted)) else None


def _same_shifted(window, wanted):
    """Constant indent shift (in columns) between find and file, or None."""
    shift = None
    for have, want in zip(window, wanted):
        if not want.strip():
            if have.strip():
                return None
            continue
        if _norm(have).strip() != _norm(want).strip():
            return None
        delta = _width(_indent(have)) - _width(_indent(want))
        if shift is None:
            shift = delta
        elif delta != shift:
            return None
    if shift is None:
        return None
    # Runs after the trailing-whitespace tier, so a zero shift here means the
    # same columns written with different characters (spaces vs tabs).
    indents = [_indent(line) for line in window if _indent(line)]
    tabs = bool(indents) and all(' ' not in indent for indent in indents)
    return shift, tabs


def _reindent(replacement, shift, tabs):
    out = []
    for line in replacement.split('\n'):
        carriage = line.endswith('\r')
        bare = line[:-1] if carriage else line
        if bare.strip():
            width = max(0, _width(_indent(bare)) + shift)
            prefix = ('\t' * (width // TAB_WIDTH) + ' ' * (width % TAB_WIDTH)) if tabs else ' ' * width
            bare = prefix + bare.lstrip(' \t')
        out.append(bare + ('\r' if carriage else ''))
    return '\n'.join(out)


def _relaxed(text, find, replacement, expected):
    """First relaxed tier whose match count equals expected; (match, counts) otherwise."""
    counts = {}
    spans = _literal_spans(_norm(text), _norm(find))
    counts['typography'] = len(spans)
    if spans and len(spans) == expected:
        # Typographic characters the matched file text never had were copy
        # artifacts in find; keep them out of the replacement as well.
        replacements = [replacement if _norm(text[a:b]) != text[a:b] else _norm(replacement) for a, b in spans]
        return Match(spans, 'typography', replacements), counts
    trailing = _window_matches(text, find, _same_trailing)
    counts['trailing_whitespace'] = len(trailing)
    if trailing and len(trailing) == expected:
        return Match([s for s, _ in trailing], 'trailing_whitespace', [replacement] * len(trailing)), counts
    shifted = _window_matches(text, find, _same_shifted)
    counts['indentation'] = len(shifted)
    if shifted and len(shifted) == expected:
        replacements = [_reindent(replacement, shift, tabs) for _, (shift, tabs) in shifted]
        return Match([s for s, _ in shifted], 'indentation', replacements), counts
    return None, counts


def _strip_line_numbers(text):
    lines = text.split('\n')
    numbered = [line for line in lines if line.strip()]
    if not numbered or not all(_LINE_NUMBER.match(line) for line in numbered):
        return None
    return '\n'.join(_LINE_NUMBER.sub('', line, count=1) for line in lines)


def locate(text, find, replacement, expected):
    """A Match for this edit, or (None, best_count) when no tier yields expected matches."""
    spans = _literal_spans(text, find)
    if spans:
        # The literal text exists: never second-guess it with a relaxed tier.
        return (Match(spans, 'exact', [replacement] * len(spans)), None) if len(spans) == expected else (None, len(spans))
    match, counts = _relaxed(text, find, replacement, expected)
    if match:
        return match, None
    stripped = _strip_line_numbers(find)
    if stripped is not None:
        new_replacement = _strip_line_numbers(replacement)
        new_replacement = replacement if new_replacement is None else new_replacement
        spans = _literal_spans(text, stripped)
        if spans and len(spans) == expected:
            return Match(spans, 'line_numbers', [new_replacement] * len(spans)), None
        if not spans:
            match, more = _relaxed(text, stripped, new_replacement, expected)
            if match:
                match.tier = 'line_numbers'
                return match, None
            counts.update({k: max(v, counts.get(k, 0)) for k, v in more.items()})
        else:
            counts['line_numbers'] = len(spans)
    # Report an ambiguous relaxed match rather than a plain miss.
    ambiguous = max(counts.values(), default=0)
    return None, ambiguous


# -- explaining a miss ---------------------------------------------------

def _visible(line):
    line = line if len(line) <= HINT_LINE_CHARS else line[:HINT_LINE_CHARS] + '…'
    return line


def _closest_start(file_lines, wanted):
    """Index where wanted most plausibly starts, voted by identical stripped lines."""
    keys = [_norm(line).strip() for line in wanted]
    by_content = {}
    for index, line in enumerate(file_lines):
        by_content.setdefault(_norm(line).strip(), []).append(index)
    votes = {}
    for offset, key in enumerate(keys):
        if len(key) < 3:
            continue
        for index in by_content.get(key, ())[:50]:
            start = index - offset
            if 0 <= start <= len(file_lines) - 1:
                votes[start] = votes.get(start, 0) + 1
    if votes:
        start, count = max(votes.items(), key=lambda item: (item[1], -item[0]))
        meaningful = sum(1 for key in keys if len(key) >= 3)
        if count * 2 >= meaningful or count >= 2:
            return start
    # No shared line: fall back to the most similar window, if any is close.
    if len(file_lines) > 5000:
        return None
    target = '\n'.join(keys)
    best, best_ratio = None, 0.6
    for start in range(0, max(1, len(file_lines) - len(wanted) + 1)):
        window = '\n'.join(_norm(line).strip() for line in file_lines[start:start + len(wanted)])
        matcher = difflib.SequenceMatcher(None, target, window, autojunk=False)
        if matcher.real_quick_ratio() <= best_ratio or matcher.quick_ratio() <= best_ratio:
            continue
        ratio = matcher.ratio()
        if ratio > best_ratio:
            best, best_ratio = start, ratio
    return best


def miss_message(text, find, replacement, number, expected, found):
    head = f'Edit {number}: found {found} matches; expected {expected}; file unchanged.'
    if found:
        return head + (' Add surrounding lines to find so it identifies one place, '
                       'or set expected_count to replace every occurrence.')
    if replacement.strip() and len(replacement.strip()) >= 12 and _norm(replacement) in _norm(text):
        return head + (' The replacement text is already in the file, so this edit was probably applied '
                       'already. Reread the file before editing again.')
    stripped = _strip_line_numbers(find)
    wanted = _find_lines(stripped if stripped is not None else find)[0]
    file_lines = [text[start:end] for start, end, _ in _lines(text)]
    if not file_lines:
        return head + ' The file is empty.'
    start = _closest_start(file_lines, wanted)
    if start is None:
        return head + ' No similar text exists in the file; reread it before editing.'
    end = min(len(file_lines), start + len(wanted))
    shown = range(start, min(end, start + HINT_LINES))
    listing = '\n'.join(f'{index + 1}|{_visible(file_lines[index])}' for index in shown)
    message = [head, f'Closest text in the file (lines {start + 1}-{shown[-1] + 1}, shown as line|text):', listing]
    for offset, want in enumerate(wanted):
        index = start + offset
        have = file_lines[index] if index < len(file_lines) else None
        if have != want:
            if have is None:
                message.append(f'Your find continues past the end of the file at line {index + 1}.')
            else:
                message.append(f'First difference at line {index + 1}: the file has {have!r} where find has {want!r}.')
            break
    message.append('Copy find exactly from the file text (without the line| prefix) and retry.')
    return '\n'.join(message)


# -- line endings ---------------------------------------------------------

_EOL = re.compile(r'\r\n|\n')


def _split_endings(text):
    contents, endings, position = [], [], 0
    for found in _EOL.finditer(text):
        contents.append(text[position:found.start()])
        endings.append(found.group())
        position = found.end()
    contents.append(text[position:])
    endings.append('')
    return contents, endings


def apply_edit(text, find, replacement, expected):
    """Apply one edit; returns (new_text, match) or (None, (view, find, replacement, found)).

    Reads show every line ending as LF, so models write find/replacement with LF.
    When the file has CRLF lines (all or some), matching runs on an LF view and the
    result is mapped back: untouched lines keep their exact bytes, each replaced
    line keeps the ending of the line it replaces, and added lines take the most
    common ending of the replaced region (or of the file).
    """
    find, replacement = find.replace('\r\n', '\n'), replacement.replace('\r\n', '\n')
    if '\r\n' not in text:
        match, found = locate(text, find, replacement, expected)
        return (match.apply(text), match) if match else (None, (text, find, replacement, found))
    contents, endings = _split_endings(text)
    view = ''.join(c + ('\n' if e else '') for c, e in zip(contents, endings))
    match, found = locate(view, find, replacement, expected)
    if match is None:
        return None, (view, find, replacement, found)
    view_starts, raw_starts, v, r = [], [], 0, 0
    for content, ending in zip(contents, endings):
        view_starts.append(v)
        raw_starts.append(r)
        v += len(content) + (1 if ending else 0)
        r += len(content) + len(ending)
    used = [e for e in endings if e]
    file_ending = Counter(used).most_common(1)[0][0] if used else '\n'

    def to_raw(offset):
        line = bisect.bisect_right(view_starts, offset) - 1
        return raw_starts[line] + (offset - view_starts[line])

    pieces = []
    for (start, end), new in zip(match.spans, match.replacements):
        first = bisect.bisect_right(view_starts, start) - 1
        last = bisect.bisect_right(view_starts, end) - 1
        region = [endings[i] for i in range(first, last + 1)
                  if endings[i] and start <= view_starts[i] + len(contents[i]) < end]
        fallback = Counter(region).most_common(1)[0][0] if region else file_ending
        parts = new.split('\n')
        rebuilt = parts[0] + ''.join((region[k] if k < len(region) else fallback) + part
                                     for k, part in enumerate(parts[1:]))
        pieces.append((to_raw(start), to_raw(end), rebuilt))
    for start, end, rebuilt in sorted(pieces, reverse=True):
        text = text[:start] + rebuilt + text[end:]
    return text, match
