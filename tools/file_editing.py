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

from tools import edit_matching, execution_control, symbol_edit

MAX_EDIT_BYTES = 10_000_000
SHARING_RETRY_DELAYS = (.025, .05, .1, .2, .4)
MAX_REVISIONS = 512
_revisions = OrderedDict()
_revision_lock = threading.Lock()
# Per (writer, path): the latest (digest before, digest after) of this writer's own successful
# writes. A find/replace edit whose revision is stale only through these is not a conflict:
# 16 of 18 real "file changed since expected_revision" refusals came right after the same
# agent's own edit of that file, with the model reusing the revision from before it.
MAX_OWN_WRITES = 8
_own_writes = {}


def _writer():
    """Who is writing: the current conversation and agent, so another agent's write is never 'own'."""
    info = getattr(execution_control.current(), 'info', None) or {}
    return info.get('conversation_id'), info.get('agent_id')


def _record_own_write(path, before, after):
    key = (_writer(), os.path.normcase(str(Path(path).resolve())))
    with _revision_lock:
        chain = _own_writes.setdefault(key, [])
        chain.append((digest(before) if before is not None else None, digest(after)))
        del chain[:-MAX_OWN_WRITES]


def _only_own_writes_since(path, expected_digest, current_digest):
    """True when the current bytes came from expected_digest's bytes through this writer's own writes only."""
    key = (_writer(), os.path.normcase(str(Path(path).resolve())))
    with _revision_lock:
        chain = list(_own_writes.get(key, ()))
    state = current_digest
    for before, after in reversed(chain):
        if after != state:
            return False  # Someone else wrote in between.
        state = before
        if state == expected_digest:
            return True
    return False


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


class EditConflict(ValueError):
    """A lines edit against a stale revision; details carry the current lines and a fresh revision."""

    def __init__(self, message, details):
        super().__init__(message)
        self.details = details


def _revision_state(path, raw, expected):
    """None when expected names exactly these bytes of this file, else 'unknown', 'other_file' or 'changed'."""
    with _revision_lock:
        record = _revisions.get(expected)
    if record is None:
        return 'unknown'
    if record[0] != os.path.normcase(str(Path(path).resolve())):
        return 'other_file'
    if raw is None or digest(raw) != record[1]:
        return 'changed'
    return None


def _check_revision(path, raw, expected, *, allow_own=False):
    """allow_own: a find/replace edit may follow this writer's own later writes (the find text
    must still match exactly once); line edits and whole-file writes never do."""
    if expected is None:
        return
    if not isinstance(expected, str):
        raise ValueError('expected_revision must be the short revision string returned by file_ops read. Reread the file.')
    state = _revision_state(path, raw, expected)
    if state == 'changed' and allow_own and raw is not None:
        with _revision_lock:
            record = _revisions.get(expected)
        if record and _only_own_writes_since(path, record[1], digest(raw)):
            return
    if state == 'unknown':
        raise ValueError('Unknown or expired expected_revision. Reread the file and copy its revision exactly; do not guess or repair it.')
    if state == 'other_file':
        raise ValueError('expected_revision belongs to a different file. Reread this target file.')
    if state == 'changed':
        if allow_own and raw is not None:
            # A formatter or command the agent ran (cargo fmt, black) changed the file: 8 real
            # edits in one night failed here, each costing a reread. The find text must still
            # match the current content exactly once, so a retry with the fresh revision is safe.
            fresh = revision(path, raw)
            message = ('File changed since expected_revision was read (a formatter, command or another program '
                       f'wrote it). File unchanged. If your find text still matches, retry with '
                       f'expected_revision={fresh}; otherwise reread the file.')
            raise EditConflict(message, {'error': message, 'path': str(path), 'revision': fresh})
        raise ValueError('File changed since expected_revision was read; reread it before editing. File unchanged.')


_LINE_CONFLICTS = {'unknown': 'expected_revision is unknown or expired',
                   'other_file': 'expected_revision belongs to a different file',
                   'changed': 'The file changed since expected_revision was read'}


def _check_line_revision(path, raw, text, edits, expected):
    """Line numbers are only meaningful against the exact content they were read from.

    A stale revision is answered with the current lines around each range and a
    fresh revision, so the model can retry at once instead of spending a read round.
    """
    if expected is None:
        raise ValueError('lines edits need expected_revision: copy the revision from your latest read or edit of '
                         'this file (read with numbered=true to see line numbers). File unchanged.')
    if not isinstance(expected, str):
        raise ValueError('expected_revision must be the short revision string returned by file_ops read. Reread the file.')
    state = _revision_state(path, raw, expected)
    if state is None:
        return
    fresh = revision(path, raw)
    lines = symbol_edit.split_lines(text)
    listing = symbol_edit.numbered(lines, symbol_edit.context_windows([e['lines'] for e in edits if 'lines' in e]))
    message = (f'{_LINE_CONFLICTS[state]}; line numbers may have moved. File unchanged. current_lines shows the file '
               f'now; retry with expected_revision={fresh}.')
    raise EditConflict(message, {'error': message, 'path': str(path), 'revision': fresh,
                                 'line_count': len(lines), 'current_lines': listing})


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


def _commit(path, updated, original, *, create=False, create_mode=None):
    """Stage beside the target; cancellation/failure cannot leave partial content.

    The final digest check catches intervening edits during preparation. Like
    ordinary filesystem editors this is optimistic, not a cross-process lock.
    """
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = stat.S_IMODE(path.stat().st_mode) if original is not None else create_mode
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
            # A successful exclusive create links these two paths to the same
            # inode. Changing the staging mode would also change the result.
            try:
                temporary.unlink(missing_ok=True)
            except PermissionError:
                if os.name != 'nt':
                    raise
                linked = path.exists() and temporary.samefile(path)
                os.chmod(temporary, stat.S_IWRITE | stat.S_IREAD)
                try:
                    temporary.unlink(missing_ok=True)
                finally:
                    if linked and mode is not None:
                        os.chmod(path, mode)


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


def _edit_entries(args):
    """(entries, anchored): anchored entries name lines or a symbol instead of find text.

    Line numbers refer to the file as read while find entries apply to the text
    left by the entries before them, so one batch never mixes the two.
    """
    edits = args.get('edits')
    if edits is not None:
        if any(key in args for key in ('find', 'replacement', 'lines', 'symbol')):
            raise ValueError('Use edits or top-level find/replacement (or lines/symbol), not both')
        if not isinstance(edits, list) or not 1 <= len(edits) <= 100:
            raise ValueError('edits must contain 1..100 edit objects')
    else:
        edits = [args]
    kinds = set()
    for number, edit in enumerate(edits, 1):
        present = [key for key in ('find', 'lines', 'symbol') if key in edit] if isinstance(edit, dict) else []
        if len(present) > 1:
            raise ValueError(f'Edit {number}: give one of find, lines or symbol, not {" and ".join(present)}; '
                             'file unchanged')
        kinds.add(present[0] if present else 'find')
    if 'find' in kinds and len(kinds) > 1:
        raise ValueError('Do not mix find entries with lines/symbol entries in one edit: line numbers refer to the '
                         'file as read, find text to the result of earlier entries. Use two edit calls. File unchanged.')
    return edits, 'find' not in kinds


def edit_text(path, args):
    path = Path(path)
    execution_control.check()
    if path.stat().st_size > MAX_EDIT_BYTES:
        raise ValueError('edit limited to 10 MB')
    raw = path.read_bytes()
    if len(raw) > MAX_EDIT_BYTES:
        raise ValueError('edit limited to 10 MB')
    _check_expected(raw, args.get('expected_sha256'))
    edits, anchored = _edit_entries(args)
    by_lines = anchored and any('lines' in edit for edit in edits)
    if not by_lines:
        _check_revision(path, raw, args.get('expected_revision'), allow_own=not anchored)
    encoding = args.get('encoding', 'utf-8-sig')
    output_encoding = 'utf-8' if encoding == 'utf-8-sig' and not raw.startswith(b'\xef\xbb\xbf') else encoding
    try:
        before = text = raw.decode(encoding)
    except UnicodeDecodeError as exc:
        raise ValueError(f'File is not valid {encoding} (byte {exc.start}); file unchanged. If it uses a legacy '
                         "encoding, read and edit it with encoding='cp1252' (or 'latin-1').") from None
    replacements = 0
    relaxed = []
    if anchored:
        if by_lines:
            _check_line_revision(path, raw, text, edits, args.get('expected_revision'))
        text = symbol_edit.apply(text, edits, path.suffix, fresh_revision=lambda: revision(path, raw))
        replacements = len(edits)
        edits_to_match = []
    else:
        edits_to_match = edits
    for number, edit in enumerate(edits_to_match, 1):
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
        _record_own_write(path, raw, updated)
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
        raise ValueError('text must be a string' + ('; write received none, so nothing was written. Send the '
                         'whole content, or write the first part and then append the rest.'
                         if text is None else ''))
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
    _record_own_write(path, original, updated)
    return {'path': str(path), 'chars_written': len(text), 'sha256': digest(updated),
            'revision': revision(path, updated)}
