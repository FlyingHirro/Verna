"""Measured file postconditions with receipts bound to the current bytes."""
import collections
import hashlib
import json
from pathlib import Path
import threading
import uuid
from tools.toolkit_support import schema, prop, result
from tools.verification import _sha256

_receipts = collections.OrderedDict()
_lock = threading.Lock()
MAX_EXACT_TEXT_CHARS = 1_000_000
SCHEMA = schema('verify_artifact', 'Verify a produced file or deletion. Supply expected SHA256 or expected text; PNG/JPEG/WebP and PDF can also be decoded and checked. Returns a receipt tied to actual bytes. This verifies stated file properties, not arbitrary external effects.', {
    'path': prop(), 'exists': prop('boolean', description='Default true; false verifies deletion.'),
    'sha256': prop(description='Expected SHA256, if known'),
    'contains': prop(description='Expected literal UTF-8 text, not a regex'),
    'text_equals': prop(description='Expected complete UTF-8 file bytes, including exact whitespace, BOM and newline style. No decoding/newline normalization. Use this to verify an exact text artifact, not just a substring.',
                        maxLength=MAX_EXACT_TEXT_CHARS),
    'min_bytes': prop('integer', minimum=1),
}, ['path'])

def take_receipt(key):
    with _lock:return _receipts.pop(key, None)

def run(args):
    path=Path(args['path']).resolve()
    expected=args.get('exists', True)
    exact = None
    if 'text_equals' in args:
        literal = args['text_equals']
        if not isinstance(literal, str) or len(literal) > MAX_EXACT_TEXT_CHARS:
            raise ValueError('text_equals must be a string of at most 1000000 characters')
        if not expected:
            raise ValueError('text_equals requires exists=true; a deletion cannot match text bytes')
        exact = literal.encode('utf-8')
    if path.exists()!=expected:raise ValueError('File existence does not match expectation')
    checks=[];digest=None
    if expected:
        if not path.is_file():raise ValueError('Expected a regular file')
        size = path.stat().st_size
        if size<args.get('min_bytes',0 if exact == b'' else 1):raise ValueError('Output is too small')
        if exact is not None and size != len(exact):
            raise ValueError('Exact UTF-8 text mismatch: file bytes must match text_equals including whitespace, BOM and trailing newlines')
        digest=_sha256(path)
        if exact is not None:
            if (path.stat().st_size != len(exact) or digest != hashlib.sha256(exact).hexdigest()
                    or path.read_bytes() != exact):
                raise ValueError('Exact UTF-8 text mismatch: file bytes must match text_equals including whitespace, BOM and trailing newlines')
            checks.append('text_equals')
        if args.get('sha256'):
            if digest!=args['sha256'].lower():raise ValueError('SHA256 mismatch')
            checks.append('sha256')
        if args.get('contains'):
            if path.stat().st_size>10_000_000:raise ValueError('Text check limited to 10 MB')
            if args['contains'] not in path.read_text(encoding='utf-8-sig'):raise ValueError('Expected text not found')
            checks.append('contains')
        if path.suffix.lower() in {'.png','.jpg','.jpeg','.webp'}:
            from PIL import Image
            with Image.open(path) as image:image.verify()
            with Image.open(path) as image:image.load()
            checks.append('decoded image')
        elif path.suffix.lower()=='.pdf':
            from pypdf import PdfReader
            if not PdfReader(path).pages:raise ValueError('PDF contains no pages')
            checks.append('readable PDF')
        if not checks:raise ValueError('Supply an expected sha256, contains or text_equals assertion for this file format')
        if _sha256(path)!=digest:raise ValueError('File changed during verification')
    else:checks.append('deleted')
    key=uuid.uuid4().hex
    with _lock:
        _receipts[key]={'path':str(path),'sha256':digest,'checks':checks,'passed':True}
        while len(_receipts)>64:_receipts.popitem(last=False)
    return result({'receipt_id':key,'path':str(path),'sha256':digest,'passed':True,'checks':checks})
