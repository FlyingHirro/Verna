"""Measured file postconditions with receipts bound to the current bytes."""
import collections
import hashlib
import json
from pathlib import Path
import threading
import uuid
from tools.toolkit_support import schema, prop, result
from tools.verification import _sha256
from tools.file_editing import lf_text

_receipts = collections.OrderedDict()
_lock = threading.Lock()
MAX_EXACT_TEXT_CHARS = 1_000_000
SCHEMA = schema('verify_artifact', 'Verify a produced file or deletion. Supply expected SHA256, expected text or an expected terminal newline; PNG/JPEG/WebP and PDF can also be decoded and checked. Returns a receipt tied to actual bytes.', {
    'path': prop(), 'exists': prop('boolean', description='Default true; false verifies deletion.'),
    'sha256': prop(description='Expected SHA256, if known'),
    'contains': prop(description='Expected literal UTF-8 text, not a regex'),
    'lf_lines': prop('array', items=prop(), description='Verify exact UTF-8 bytes from an array of lines, each ending with LF. Use instead of text_equals for LF-terminated files. Supply line contents without newline escapes.'),
    'text_equals': prop(description=r'Expected entire UTF-8 text, byte-for-byte including BOM, whitespace and line endings. In JSON arguments, \n decodes to a line break (LF byte 0A), while \\n decodes to literal backslash and n. Include a real terminal line break if required; assert trailing_newline independently.',
                        maxLength=MAX_EXACT_TEXT_CHARS),
    'trailing_newline': prop('boolean', description='Independent text check. True requires an LF, CRLF or CR at the end of the file; false requires no terminal line break. Omit to observe the ending only when checking text.'),
    'min_bytes': prop('integer', minimum=1),
}, ['path'])

def take_receipt(key):
    with _lock:return _receipts.pop(key, None)


def _line_ending(path, size):
    with path.open('rb') as stream:
        stream.seek(max(0, size - 2))
        tail = stream.read(2)
    return next((name for suffix, name in (
        (b'\r\n', 'CRLF'), (b'\n', 'LF'), (b'\r', 'CR'),
        (br'\n', 'literal backslash+n'), (br'\r', 'literal backslash+r'),
    ) if tail.endswith(suffix)), 'none')


class AssertionFailure(ValueError):
    assertion_failed = True

    def __init__(self, path, message):
        super().__init__(message)
        self.path = str(path)
        try:
            self.digest = _sha256(path) if path.is_file() else None
        except OSError:
            self.digest = None


def run(args):
    path=Path(args['path']).resolve()
    expected=args.get('exists', True)
    newline = args.get('trailing_newline')
    if 'trailing_newline' in args and (type(newline) is not bool or not expected):
        raise ValueError('trailing_newline must be a boolean and requires exists=true')
    exact = None
    if 'lf_lines' in args:
        if 'text_equals' in args:
            raise ValueError('Choose either text_equals or lf_lines')
        args = {**args, 'text_equals': lf_text(args['lf_lines'], MAX_EXACT_TEXT_CHARS)}
    if 'text_equals' in args:
        literal = args['text_equals']
        if not isinstance(literal, str) or len(literal) > MAX_EXACT_TEXT_CHARS:
            raise ValueError('text_equals must be a string of at most 1000000 characters')
        if not expected:
            raise ValueError('text_equals requires exists=true; a deletion cannot match text bytes')
        exact = literal.encode('utf-8')
    try:
        return _measure(path, args, expected, exact, newline)
    except AssertionFailure:
        raise
    except (OSError, UnicodeError) as exc:
        raise AssertionFailure(path, f'Cannot inspect the requested bytes: {exc}') from exc


def _measure(path, args, expected, exact, newline):
    if path.exists()!=expected:raise AssertionFailure(path, 'File existence does not match expectation')
    checks=[];digest=None
    observation = {}
    if expected:
        if not path.is_file():raise AssertionFailure(path, 'Expected a regular file')
        size = path.stat().st_size
        if size < args.get('min_bytes', 0 if exact == b'' or newline is not None else 1):
            raise AssertionFailure(path, 'Output is too small')
        if exact is not None or 'contains' in args or newline is not None:
            ending = _line_ending(path, size)
            observation = {'terminal_line_ending': ending,
                           'has_trailing_newline': ending in {'LF', 'CRLF', 'CR'}}
            if newline is not None:
                if observation['has_trailing_newline'] != newline:
                    raise AssertionFailure(path, f'Terminal newline mismatch: expected trailing_newline={str(newline).lower()}; observed {ending}')
                checks.append('trailing_newline')
        if exact is not None:
            mismatch = (f'Exact UTF-8 text mismatch: observed ending: {ending}. Inspect the file. '
                        'For LF-terminated text, supply lf_lines with one item per line in file_ops and verify_artifact.')
            if size != len(exact):
                raise AssertionFailure(path, mismatch)
        digest=_sha256(path)
        if exact is not None:
            if digest != hashlib.sha256(exact).hexdigest() or path.read_bytes() != exact:
                raise AssertionFailure(path, mismatch)
            checks.append('text_equals')
        if args.get('sha256'):
            if digest!=args['sha256'].lower():raise AssertionFailure(path, 'SHA256 mismatch')
            checks.append('sha256')
        if args.get('contains'):
            if path.stat().st_size>10_000_000:raise AssertionFailure(path, 'Text check limited to 10 MB')
            if args['contains'] not in path.read_text(encoding='utf-8-sig'):raise AssertionFailure(path, 'Expected text not found')
            checks.append('contains')
        if path.suffix.lower() in {'.png','.jpg','.jpeg','.webp'}:
            from PIL import Image
            try:
                with Image.open(path) as image:
                    image.verify()
                with Image.open(path) as image:
                    image.load()
            except Exception as exc:
                raise AssertionFailure(path, 'Image decoding failed') from exc
            checks.append('decoded image')
        elif path.suffix.lower()=='.pdf':
            from pypdf import PdfReader
            try:
                pages = len(PdfReader(path).pages)
            except Exception as exc:
                raise AssertionFailure(path, 'PDF decoding failed') from exc
            if not pages:
                raise AssertionFailure(path, 'PDF contains no pages')
            checks.append('readable PDF')
        if not checks:raise ValueError('Supply an expected sha256, contains, text_equals or trailing_newline assertion for this file format')
        if _sha256(path)!=digest:raise AssertionFailure(path, 'File changed during verification')
    else:checks.append('deleted')
    key=uuid.uuid4().hex
    with _lock:
        _receipts[key]={'path':str(path),'sha256':digest,'checks':checks,'passed':True,**observation}
        while len(_receipts)>64:_receipts.popitem(last=False)
    return result({'receipt_id':key,'path':str(path),'sha256':digest,'passed':True,'checks':checks,**observation})
