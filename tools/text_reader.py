"""Bounded, resumable text reads shared by the public file tools."""
from pathlib import Path
from tools import execution_control

DEFAULT_MAX_CHARS = 16000
MAX_CHARS = 40000

READ_PROPERTIES = {
    'offset': {'type': 'integer', 'minimum': 0,
               'description': 'Character offset, not bytes. Continue with returned next_offset.'},
    'max_chars': {'type': 'integer', 'minimum': 1, 'maximum': MAX_CHARS,
                  'description': 'Page size in characters; default 16000, maximum 40000. Read whole files in one page when they fit.'},
    'start_line': {'type': 'integer', 'minimum': 1,
                   'description': 'Start at this 1-based line (e.g. a grep match). Do not combine with offset.'},
    'encoding': {'type': 'string', 'description': 'Default utf-8-sig.'},
    'numbered': {'type': 'boolean', 'description': 'Read: show N| line numbers (for lines edits).'},
}
NUMBER_WIDTH = 4


def numbered_line(number, content, width=NUMBER_WIDTH):
    """'  12| code': the one line-number format reads and edit conflicts show."""
    return f'{number:>{width}}| {content}'


def number_page(text, first_line, budget, more):
    """(numbered text, raw characters it covers) for a page starting on first_line.

    The numbered text fits budget and ends on a whole line, so next_offset always
    lands on a line start; only a single line longer than the page is cut.
    """
    rows = text.split('\n')
    ended_with_break = rows[-1] == ''
    if ended_with_break:
        rows.pop()
    width = max(NUMBER_WIDTH, len(str(first_line + len(rows))))
    out, size, used = [], 0, 0
    for index, content in enumerate(rows):
        newline = index < len(rows) - 1 or ended_with_break
        if not newline and more and out:
            break  # The read cut this last line short; the next page starts on it.
        piece = numbered_line(first_line + index, content, width) + ('\n' if newline else '')
        if size + len(piece) > budget:
            if not out:  # One line longer than the page: show what fits and continue mid-line.
                cut = max(1, budget - len(numbered_line(first_line + index, '', width)))
                if cut >= len(content):
                    out.append(piece)
                    used = len(content) + newline
                else:
                    out.append(numbered_line(first_line + index, content[:cut], width))
                    used = cut
            break
        out.append(piece)
        size += len(piece)
        used += len(content) + newline
    return ''.join(out), used


def _integer(args, name, default, minimum):
    value = args.get(name, default)
    if type(value) is not int or value < minimum:
        raise ValueError(f'{name} must be an integer >= {minimum}')
    return value


def read_text_page(path, args):
    offset = _integer(args, 'offset', 0, 0)
    start_line = _integer(args, 'start_line', 1, 1)
    maximum = min(MAX_CHARS, _integer(args, 'max_chars', DEFAULT_MAX_CHARS, 1))
    if 'offset' in args and 'start_line' in args:
        raise ValueError('Use offset or start_line, not both')
    path = Path(path).expanduser().absolute()
    execution_control.check()
    with path.open(encoding=args.get('encoding', 'utf-8-sig'), errors='replace') as source:
        skipped = 0
        line = 1
        # Never allocate the entire prefix or a potentially enormous single line.
        while skipped < offset or line < start_line:
            execution_control.check()
            part = (source.read(min(65536, offset - skipped)) if 'start_line' not in args
                    else source.readline(65536))
            if not part:
                break
            skipped += len(part)
            line += part.count('\n')
        text = source.read(maximum)
        more = bool(source.read(1))
        size = path.stat().st_size
    execution_control.check()
    if args.get('numbered'):
        shown, used = number_page(text, line, maximum, more)
        more = more or used < len(text)
        text, next_offset = shown, skipped + used
    else:
        next_offset = skipped + len(text)
    page = {'path': str(path), 'text': text, 'offset': skipped,
            'next_offset': next_offset if more else None,
            'truncated': more, 'size_bytes': size,
            'continuation': 'Call this tool with the same path and offset=next_offset.' if more else None}
    if '\ufffd' in text and 'encoding' not in args:
        # Bytes that are not UTF-8 were replaced; without this the model edits
        # with text copied from a lossy read and the exact match fails.
        page['decoding_errors'] = True
        page['encoding_hint'] = ("Some bytes are not valid UTF-8 (shown as \ufffd). If the file uses a legacy "
                                 "encoding, read it again with encoding='cp1252' (or 'latin-1') and pass the "
                                 "same encoding when editing it.")
    return page
