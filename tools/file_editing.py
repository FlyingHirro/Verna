"""Atomic text mutations with stale-read checks and reviewable batch edits."""
import difflib
import hashlib
import os
from pathlib import Path
import stat
import tempfile
import threading
from collections import OrderedDict
import secrets

from tools import edit_matching, execution_control

MAX_EDIT_BYTES = 10_000_000
SHARING_RETRY_DELAYS = (.025, .05, .1, .2, .4)
MAX_REVISIONS = 512
_revisions = OrderedDict()
_revision_lock = threading.Lock()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def revision(path, raw):
    """Short process-local reference bound to a path and the full content digest."""
    record = (os.path.normcase(str(Path(path).resolve())), digest(raw))
    with _revision_lock:
        token = 'r' + secrets.token_hex(5)
        while token in _revisions:
            token = 'r' + secrets.token_hex(5)
        _revisions[token] = record
        while len(_revisions) > MAX_REVISIONS:
            _revisions.popitem(last=False)
    return token


def _check_revision(path, raw, expected):
    if expected is None:
        return
    if not isinstance(expected, str):
        raise ValueError('expected_revision must be the short revision string returned by file_ops read. Reread the file.')
    with _revision_lock:
        record = _revisions.get(expected)
    if record is None:
        raise ValueError('Unknown or expired expected_revision. Reread the file and copy its revision exactly; do not guess or repair it.')
    if record[0] != os.path.normcase(str(Path(path).resolve())):
        raise ValueError('expected_revision belongs to a different file. Reread this target file.')
    if raw is None or digest(raw) != record[1]:
        raise ValueError('File changed since expected_revision was read; reread it before editing. File unchanged.')


def _check_expected(raw, expected):
    if expected is None:
        return
    if not isinstance(expected, str) or len(expected) != 64 or any(c not in '0123456789abcdefABCDEF' for c in expected):
        raise ValueError('expected_sha256 must be the full 64-character hexadecimal SHA-256 from a recent read. '
                         'Copy the full value exactly, or omit this optional hash and reread/rely on the core read guard; '
                         'expected_revision accepts the shorter revision from file_ops read. Do not guess or repair hashes.')
    if raw is None or digest(raw) != expected.lower():
        raise ValueError('File changed since the supplied expected_sha256; reread it before editing. File unchanged.')


def _windows_delete_access_error(path):
    """Probe DELETE sharing without deleting, changing attributes or ACLs."""
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes, close.restype = [wintypes.HANDLE], wintypes.BOOL
    # DELETE access, sharing all access, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL.
    handle = create(str(path), 0x00010000, 7, None, 3, 128, None)
    if handle == ctypes.c_void_p(-1).value:
        return ctypes.get_last_error()
    close(handle)
    return None


def _sharing_violation(error, temporary, path):
    code = getattr(error, 'winerror', None)
    if code in {32, 33}:
        return True
    if code != 5 or os.name != 'nt':
        return False
    # MoveFileEx can report ACCESS_DENIED for a handle denying FILE_SHARE_DELETE.
    # Distinguish that from genuine access denial instead of retrying all EACCES.
    try:
        for candidate in (temporary, path):
            if candidate.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY:
                return False
        return any(_windows_delete_access_error(candidate) in {32, 33} for candidate in (temporary, path))
    except OSError:
        return False


def _replace_staged(temporary, path, original):
    """Retry short-lived Windows sharing locks, retaining all commit guards."""
    waiting = threading.Event()
    for attempt in range(len(SHARING_RETRY_DELAYS) + 1):
        execution_control.check()
        try:
            # Recheck after every wait so retries cannot overwrite an edit
            # made by another application while the destination was locked.
            if (not path.exists() or path.stat().st_size != len(original)
                    or digest(path.read_bytes()) != digest(original)):
                raise ValueError('File changed while preparing the edit; reread it. File unchanged by this operation.')
            os.replace(temporary, path)
            return
        except PermissionError as error:
            if attempt == len(SHARING_RETRY_DELAYS) or not _sharing_violation(error, temporary, path):
                raise
            execution_control.wait(waiting, SHARING_RETRY_DELAYS[attempt])


def _commit(path, updated, original, *, create=False):
    """Stage beside the target; cancellation/failure cannot leave partial content.

    The final digest check catches intervening edits during preparation. Like
    ordinary filesystem editors this is optimistic, not a cross-process lock.
    """
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = stat.S_IMODE(path.stat().st_mode) if original is not None else None
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(prefix='.' + path.name + '.verna-', suffix='.tmp',
                                         dir=path.parent, delete=False) as target:
            temporary = Path(target.name)
            target.write(updated)
            target.flush()
            os.fsync(target.fileno())
        if mode is not None:
            os.chmod(temporary, mode)
        execution_control.check()
        if create:
            # Unlike exists()+replace(), linking cannot overwrite a file that
            # another process creates between the check and the commit.
            try:
                os.link(temporary, path)
            except FileExistsError:
                raise
            except OSError:
                # FAT32/exFAT drives and some network shares have no hard links:
                # reserve the name exclusively, then move the staged bytes over it.
                descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(descriptor)
                os.replace(temporary, path)
                temporary = None
        else:
            _replace_staged(temporary, path, original)
            temporary = None
    finally:
        if temporary is not None:
            # A staged copy of a read-only Windows file may itself be read-only.
            if temporary.exists():
                os.chmod(temporary, stat.S_IWRITE | stat.S_IREAD)
            temporary.unlink(missing_ok=True)


def _diff(before, after, path):
    chunks, size, truncated = [], 0, False
    for chunk in difflib.unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
                                      fromfile=str(path), tofile=str(path), n=3):
        if not chunk.endswith('\n'):
            chunk += '\n\\ No newline at end of file\n'
        if size + len(chunk) > 6000:
            chunks.append(chunk[:6000 - size])
            truncated = True
            break
        chunks.append(chunk)
        size += len(chunk)
    return ''.join(chunks), truncated


def edit_text(path, args):
    path = Path(path)
    execution_control.check()
    if path.stat().st_size > MAX_EDIT_BYTES:
        raise ValueError('edit limited to 10 MB')
    raw = path.read_bytes()
    if len(raw) > MAX_EDIT_BYTES:
        raise ValueError('edit limited to 10 MB')
    _check_expected(raw, args.get('expected_sha256'))
    _check_revision(path, raw, args.get('expected_revision'))
    encoding = args.get('encoding', 'utf-8-sig')
    output_encoding = 'utf-8' if encoding == 'utf-8-sig' and not raw.startswith(b'\xef\xbb\xbf') else encoding
    try:
        before = text = raw.decode(encoding)
    except UnicodeDecodeError as exc:
        raise ValueError(f'File is not valid {encoding} (byte {exc.start}); file unchanged. If it uses a legacy '
                         "encoding, read and edit it with encoding='cp1252' (or 'latin-1').") from None
    edits = args.get('edits')
    if edits is not None:
        if 'find' in args or 'replacement' in args:
            raise ValueError('Use edits or top-level find/replacement, not both')
        if not isinstance(edits, list) or not 1 <= len(edits) <= 100:
            raise ValueError('edits must contain 1..100 edit objects')
    else:
        edits = [args]
    replacements = 0
    relaxed = []
    for number, edit in enumerate(edits, 1):
        execution_control.check()
        if not isinstance(edit, dict) or not isinstance(edit.get('find'), str) or not edit['find']:
            raise ValueError(f'Edit {number}: find must be a nonempty string; file unchanged')
        if not isinstance(edit.get('replacement'), str):
            raise ValueError(f'Edit {number}: replacement must be a string; file unchanged')
        expected = edit.get('expected_count', args.get('expected_count', 1))
        if type(expected) is not int or expected < 1:
            raise ValueError(f'Edit {number}: expected_count must be a positive integer; file unchanged')
        # Reads show LF; apply_edit maps LF edits onto CRLF or mixed files line by line.
        updated_text, match = edit_matching.apply_edit(text, edit['find'], edit['replacement'], expected)
        if updated_text is None:
            view, find, replacement, found = match
            raise ValueError(edit_matching.miss_message(view, find, replacement, number, expected, found))
        text = updated_text
        replacements += len(match.spans)
        if match.tier != 'exact':
            relaxed.append({'edit': number, 'tier': match.tier})
    updated = text.encode(output_encoding)
    if len(updated) > MAX_EDIT_BYTES:
        raise ValueError('edited result limited to 10 MB; file unchanged')
    preview, truncated = _diff(before, text, path)
    if not args.get('dry_run') and updated != raw:
        _commit(path, updated, raw)
    report = {'path': str(path), 'replacements': replacements, 'edits_applied': len(edits),
              'changed': updated != raw, 'dry_run': bool(args.get('dry_run')),
              'before_sha256': digest(raw), 'sha256': digest(updated),
              'revision': revision(path, raw if args.get('dry_run') else updated),
              'diff': preview, 'diff_truncated': truncated}
    if relaxed:
        report['relaxed_matches'] = relaxed
        report['note'] = ('find was not an exact copy of the file text; it matched after ignoring '
                          + ', '.join(sorted({item['tier'].replace('_', ' ') for item in relaxed}))
                          + '. Check the diff, and copy text exactly from the file next time.')
    return report


def lf_text(lines, limit):
    """Render explicit lines without interpreting backslashes in their contents."""
    if not isinstance(lines, list) or any(not isinstance(line, str) or '\r' in line or '\n' in line for line in lines):
        raise ValueError('lf_lines must be an array of strings without embedded line breaks')
    if sum(len(line) + 1 for line in lines) > limit:
        raise ValueError('lf_lines exceeds the text length limit')
    return '\n'.join(lines) + ('\n' if lines else '')


def write_text(path, args, *, append=False):
    path = Path(path)
    text = args.get('text')
    if 'lf_lines' in args:
        if 'text' in args:
            raise ValueError('Choose either text or lf_lines')
        text = lf_text(args['lf_lines'], MAX_EDIT_BYTES)
    if not isinstance(text, str):
        raise ValueError('text must be a string')
    execution_control.check()
    if path.exists() and path.stat().st_size > MAX_EDIT_BYTES:
        raise ValueError('atomic text writes limited to existing files of 10 MB')
    original = path.read_bytes() if path.exists() else None
    if original is not None and not append and not args.get('overwrite'):
        raise FileExistsError(f'{path} exists; use overwrite=true to replace it')
    _check_expected(original, args.get('expected_sha256'))
    _check_revision(path, original, args.get('expected_revision'))
    encoding = args.get('encoding', 'utf-8')
    # Appending utf-8-sig must not insert another BOM in the middle of a file.
    if append and original and encoding == 'utf-8-sig':
        encoding = 'utf-8'
    updated = (original or b'') + text.encode(encoding) if append else text.encode(encoding)
    if len(updated) > MAX_EDIT_BYTES:
        raise ValueError('atomic text writes limited to 10 MB; file unchanged')
    _commit(path, updated, original, create=original is None)
    return {'path': str(path), 'chars_written': len(text), 'sha256': digest(updated),
            'revision': revision(path, updated)}
