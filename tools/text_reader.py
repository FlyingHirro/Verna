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
}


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
    page = {'path': str(path), 'text': text, 'offset': skipped,
            'next_offset': skipped + len(text) if more else None,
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
