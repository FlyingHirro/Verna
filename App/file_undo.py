"""Local preimages of supported task mutations and conflict-aware restoration."""
import ast
import contextvars
import json
import os
import re
import sqlite3
import stat
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

from tools import operation_guard, workspace_store
from tools.file_editing import MAX_EDIT_BYTES, _commit, digest


_action = contextvars.ContextVar('verna_file_undo_action', default=None)
_ACTIVE = {'queued', 'running', 'waiting', 'resuming'}
_MAX_TASK_BYTES = 100_000_000
# Markers for paths a snapshot never produces; a stored snapshot is JSON metadata.
_MISSING = 'missing'
_DIR = 'directory'
_COMMAND_TOOLS = {'run_command', 'execute_code'}


def _command_target(args):
    """The one obvious existing file a command deletes, or None.

    Only argv rm, a bare Path(...).unlink() and a bare ``rm`` shell command: anything with
    redirection, chains or multiple targets stays outside the undo ledger.
    """
    if not isinstance(args, dict):
        return None
    base = os.path.abspath(str(args.get('cwd') or os.getcwd()))
    names = None
    argv = args.get('argv')
    if isinstance(argv, list) and argv and str(argv[0]) == 'rm':
        names = [str(item) for item in argv[1:] if not str(item).startswith('-')]
    elif args.get('language') == 'python' and isinstance(args.get('code'), str):
        try:
            tree = ast.parse(args['code'])
        except SyntaxError:
            return None
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr == 'unlink' and isinstance(node.value, ast.Call):
                call = node.value
                if isinstance(call.func, ast.Name) and call.func.id == 'Path' and len(call.args) == 1:
                    value = call.args[0]
                    if isinstance(value, ast.Constant) and isinstance(value.value, str):
                        names = [value.value]
                        break
    elif args.get('language') == 'shell' and isinstance(args.get('command'), str):
        match = re.fullmatch(r'rm +(?:-[A-Za-z]+ +)*([^;|&<>]+)', args['command'].strip())
        if match:
            names = match.group(1).split()
    if not names or len(names) != 1:
        return None
    target = Path(base, names[0])
    if not target.is_absolute() or not target.is_file():
        return None
    return target


class Unsupported(ValueError):
    pass


@contextmanager
def action(action_id, task_id, conversation_id):
    token = _action.set((action_id, task_id, conversation_id) if task_id and conversation_id else None)
    try:
        yield
    finally:
        _action.reset(token)


@contextmanager
def _connect():
    with workspace_store.connect() as conn:
        conn.execute('''CREATE TABLE IF NOT EXISTS file_undo (
            id INTEGER PRIMARY KEY, action_id INTEGER, task_id TEXT NOT NULL,
            conversation_id INTEGER NOT NULL, path TEXT NOT NULL, state TEXT NOT NULL,
            original BLOB, before TEXT, after TEXT, detail TEXT
        )''')
        conn.execute('CREATE INDEX IF NOT EXISTS file_undo_conversation ON file_undo(conversation_id, task_id)')
        conn.execute('CREATE INDEX IF NOT EXISTS file_undo_path ON file_undo(path, id)')
        # Per-task quota and discard queries ran as full scans inside BEGIN IMMEDIATE.
        conn.execute('CREATE INDEX IF NOT EXISTS file_undo_task ON file_undo(task_id)')
        conn.execute('PRAGMA secure_delete=ON')
        yield conn


def _snapshot(path):
    if os.path.normcase(os.path.realpath(path)) != os.path.normcase(str(path)):
        raise Unsupported('Caminho redirecionado por link ou junção.')
    try:
        before = path.lstat()
    except FileNotFoundError:
        return None, None
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        raise Unsupported('O alvo precisa ser um arquivo regular sem outros links.')
    if before.st_size > MAX_EDIT_BYTES:
        raise Unsupported('Arquivo acima de 10 MB.')
    with path.open('rb') as source:
        raw = source.read(MAX_EDIT_BYTES + 1)
        after = os.fstat(source.fileno())
    def metadata(value):
        return [value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, stat.S_IMODE(value.st_mode)]
    if len(raw) > MAX_EDIT_BYTES or metadata(before) != metadata(after) or metadata(before) != metadata(path.lstat()):
        raise operation_guard.FileConflict('O arquivo mudou durante a leitura.')
    return json.dumps([*metadata(before), digest(raw)]), raw


@contextmanager
def capture(name, args, verify):
    owner = _action.get()
    if not owner or not (name == 'write_file' or name == 'file_ops' and args.get('action') in operation_guard.MUTATIONS
                         or name in _COMMAND_TOOLS):
        yield
        return
    if args.get('dry_run'):
        yield
        return
    if name not in _COMMAND_TOOLS and not args.get('path'):
        yield
        return
    action_id, task_id, cid = owner
    op, before, original, reason = None, None, None, None
    if name in _COMMAND_TOOLS:
        target = _command_target(args)
        if target is None:
            yield
            return
        path = target
        # HEAD and the index may both differ from the user's current draft.
        op = {'op': 'stored'}
    else:
        path = Path(args['path']).absolute()
        if path.parent == Path(workspace_store.DB_PATH).absolute().parent and path.name.startswith(Path(workspace_store.DB_PATH).name):
            yield
            return
        if name == 'write_file':
            op = {'op': 'write'}
        elif args['action'] == 'mkdir':
            op = {'op': 'mkdir'}
        elif args['action'] in {'move', 'rename'}:
            destination = args.get('destination')
            if not destination:
                yield
                return
            op = {'op': 'move', 'destination': str(Path(destination).absolute())}
            if op['destination'] == os.path.normcase(str(path)):
                raise Unsupported('Origem e destino são o mesmo caminho.')
        else:
            op = {'op': 'write'}
    if op is None:
        yield
        return
    if reason is None:
        try:
            before, original = _snapshot(path)
        except (Unsupported, operation_guard.FileConflict, OSError) as exc:
            reason = str(exc)
    before_value = before if before is not None else _MISSING
    detail = json.dumps(op)
    with _connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        if original is not None:
            saved = conn.execute('SELECT coalesce(sum(length(original)), 0) FROM file_undo WHERE task_id=?',
                                 (task_id,)).fetchone()[0]
            if saved + len(original) > _MAX_TASK_BYTES:
                original = None
                reason = 'Limite de 100 MB de originais por tarefa.'
        row_id = conn.execute('''INSERT INTO file_undo
            (action_id, task_id, conversation_id, path, state, original, before, detail)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
            (action_id, task_id, cid, os.path.normcase(str(path)),
             'unavailable' if reason else 'pending', original, before_value, detail)).lastrowid
    if reason:
        yield
        return
    try:
        verify()
    except BaseException:
        with _connect() as conn:
            conn.execute("DELETE FROM file_undo WHERE id=?", (row_id,))
        raise
    try:
        yield
    finally:
        try:
            if op['op'] == 'mkdir':
                after = _DIR if path.is_dir() else _MISSING
                state = 'changed' if path.is_dir() else 'unchanged'
            elif op['op'] == 'move':
                dest_meta, _ = _snapshot(Path(op['destination']))
                after = _MISSING if dest_meta is None else dest_meta
                # A moved file keeps its bytes, so compare existence, not the snapshot.
                state = 'changed' if dest_meta is not None and not path.exists() else 'unchanged'
            else:
                after, _ = _snapshot(path)
                after = _MISSING if after is None else after
                state = 'changed' if after != before_value else 'unchanged'
            reason = None
            detail_after = detail
        except (Unsupported, operation_guard.FileConflict, OSError) as exc:
            after, state, reason, detail_after = None, 'unavailable', str(exc), None
        with _connect() as conn:
            if state == 'unchanged':
                conn.execute('DELETE FROM file_undo WHERE id=?', (row_id,))
            else:
                conn.execute('UPDATE file_undo SET state=?, after=?, detail=? WHERE id=?',
                             (state, after, reason or detail_after, row_id))


def listing(conversation_id, tasks):
    with _connect() as conn:
        rows = conn.execute('''SELECT id, action_id, task_id, path, state, detail FROM file_undo
            WHERE conversation_id=? ORDER BY id DESC''', (conversation_id,)).fetchall()
    groups = defaultdict(list)
    actions = {}
    for row in rows:
        item = dict(row)
        groups[row['task_id']].append(item)
        if row['action_id'] is not None:
            actions[row['action_id']] = item
    summaries = []
    for task in tasks:
        entries = groups.get(task['id'])
        if entries:
            summaries.append({
                'id': task['id'], 'objective': task['objective'], 'started': task['started'],
                'active': task['status'] in _ACTIVE,
                'files': sorted({item['path'] for item in entries if item['state'] == 'changed'}),
                'restored': len({item['path'] for item in entries if item['state'] == 'restored'}),
                'unavailable': [item for item in entries if item['state'] in {'unavailable', 'pending', 'restoring'}],
            })
    return summaries, actions


def original_bytes(conversation_id, task_id, path):
    """The stored original of ``path`` before the task first touched it, or None (it did not exist)."""
    with _connect() as conn:
        row = conn.execute('''SELECT original FROM file_undo WHERE conversation_id=? AND task_id=? AND path=?
            ORDER BY id LIMIT 1''', (conversation_id, task_id, path)).fetchone()
    return row[0] if row else None


def _restore_path(path, task_id, cid):
    args = {'action': 'write', 'path': str(path)}
    with _connect() as conn:
        last = conn.execute('''SELECT detail FROM file_undo WHERE conversation_id=? AND task_id=?
            AND path=? AND state='changed' ORDER BY id DESC LIMIT 1''', (cid, task_id, str(path))).fetchone()
        if last and _row_op(last)[0] == 'move':
            args.update(action='move', destination=_row_op(last)[1]['destination'])
    with operation_guard.guard('file_ops', args, {}) as verify:
        with _connect() as conn:
            rows = conn.execute('''SELECT * FROM file_undo WHERE conversation_id=? AND task_id=?
                AND path=? AND state!='restored' ORDER BY id''', (cid, task_id, str(path))).fetchall()
            if not rows:
                return
            if any(row['state'] != 'changed' for row in rows):
                raise operation_guard.FileConflict('Há uma operação sem restauração segura neste caminho.')
            if conn.execute('''SELECT 1 FROM file_undo WHERE path=? AND id>? AND state!='restored' LIMIT 1''',
                            (str(path), rows[-1]['id'])).fetchone():
                raise operation_guard.FileConflict('O caminho tem alterações de uma tarefa posterior.')
        kind, op = _row_op(rows[-1])
        if op.get('destination') != args.get('destination'):
            raise operation_guard.FileConflict('O destino mudou durante a restauração.')
        if any(a['after'] != b['before'] or _row_op(a)[0] == 'move' for a, b in zip(rows, rows[1:])):
            raise operation_guard.FileConflict('O arquivo mudou entre operações da tarefa.')
        ids = [(row['id'],) for row in rows]
        # Older ledgers marked tracked deletions as git but also saved the working bytes.
        # Never substitute HEAD for missing or corrupt preimages.
        if kind != 'mkdir' and rows[0]['before'] != _MISSING and (
                rows[0]['original'] is None or digest(rows[0]['original']) != _digest_of(rows[0]['before'])):
            raise operation_guard.FileConflict('Não foi possível confirmar o original salvo.')
        if kind in {'mkdir', 'move'}:
            with _connect() as conn:
                conn.executemany("UPDATE file_undo SET state='restoring' WHERE id=?", ids)
            try:
                _restore_special(kind, op, path, rows, verify)
            except Exception:
                with _connect() as conn:
                    conn.executemany("UPDATE file_undo SET state='changed' WHERE id=?", ids)
                raise
        else:
            gone = rows[-1]['after'] == _MISSING
            current, raw = _snapshot(path)
            if current != (None if gone else rows[-1]['after']):
                raise operation_guard.FileConflict('O arquivo mudou depois da tarefa.')
            if not path.parent.is_dir():
                raise operation_guard.FileConflict('A pasta do arquivo não existe mais.')
            with _connect() as conn:
                conn.executemany("UPDATE file_undo SET state='restoring' WHERE id=?", ids)
            try:
                verify()
                checked, _ = _snapshot(path)
                if checked != current:
                    raise operation_guard.FileConflict('O arquivo mudou durante a restauração.')
                original = rows[0]['original']
                if original is None:
                    if current is not None:
                        path.unlink()
                else:
                    _commit(path, original, raw, create=current is None, create_mode=_original_mode(rows[0]))
            except Exception:
                with _connect() as conn:
                    conn.executemany("UPDATE file_undo SET state='changed' WHERE id=?", ids)
                raise
        restored, restored_raw = _snapshot(path)
        if not _restore_confirmed(kind, rows, restored, restored_raw):
            raise operation_guard.FileConflict('O estado final da restauração não pôde ser confirmado.')
        with _connect() as conn:
            conn.executemany("UPDATE file_undo SET state='restored', original=NULL WHERE id=?", ids)
            # Atomic replacement changes inode/mtime. Rebind only the exact predecessor
            # whose full after-stamp was captured before this task, never just a hash match.
            if restored and _digest_of(restored) == _digest_of(rows[0]['before']):
                previous = conn.execute('''SELECT id, path, detail FROM file_undo
                    WHERE state='changed' AND id<? AND after=? ORDER BY id DESC LIMIT 1''',
                    (rows[0]['id'], rows[0]['before'])).fetchone()
                if previous:
                    target = _row_op(previous)[1].get('destination', previous['path'])
                    if os.path.normcase(target) == os.path.normcase(str(path)):
                        conn.execute('UPDATE file_undo SET after=? WHERE id=?', (restored, previous['id']))


def _row_op(row):
    try:
        op = json.loads(row['detail']) if row['detail'] else {}
    except ValueError:
        op = {}
    return op.get('op'), op


def _digest_of(meta):
    if meta is None or meta in {_MISSING, _DIR, 'git'}:
        return None
    try:
        return json.loads(meta)[-1]
    except (TypeError, ValueError, IndexError):
        return None


def _original_mode(row):
    # Old entries may predate the saved permission bits.
    try:
        return json.loads(row['before'])[4] & 0o777
    except (ValueError, TypeError, IndexError):
        return None


def _restore_special(kind, op, path, rows, verify):
    if kind == 'mkdir':
        if rows[-1]['after'] != _DIR:
            raise operation_guard.FileConflict('A pasta mudou depois da tarefa.')
        if path.exists():
            verify()
            try:
                path.rmdir()
            except OSError as exc:
                raise operation_guard.FileConflict(f'A pasta ainda tem conteúdo: {exc}') from exc
        return
    if kind == 'move':
        destination = Path(op['destination'])
        dest_meta, _ = _snapshot(destination)
        if dest_meta is None:
            raise operation_guard.FileConflict('O destino da movimentação não existe mais.')
        if rows[-1]['after'] != dest_meta:
            raise operation_guard.FileConflict('O destino mudou depois da tarefa.')
        if _digest_of(dest_meta) != _digest_of(rows[-1]['before']):
            raise operation_guard.FileConflict('O destino tem conteúdo diferente do original.')
        if path.exists():
            raise operation_guard.FileConflict('A origem já existe; a movimentação não pode ser desfeita.')
        if not path.parent.is_dir():
            raise operation_guard.FileConflict('A pasta da origem não existe mais.')
        verify()
        if _snapshot(destination)[0] != dest_meta or _snapshot(path)[0] is not None:
            raise operation_guard.FileConflict('A movimentação mudou durante a restauração.')
        original = rows[0]['original']
        if len(rows) == 1:
            # Reserve the original name atomically and retain the file's metadata.
            # Cross-device moves and filesystems without links use the stored bytes.
            try:
                os.link(destination, path)
            except FileExistsError:
                raise
            except OSError:
                pass
            else:
                destination.unlink()
                return
        if original is not None:
            _commit(path, original, None, create=True, create_mode=_original_mode(rows[0]))
        if _snapshot(destination)[0] != dest_meta:
            raise operation_guard.FileConflict('O destino mudou durante a restauração.')
        destination.unlink()
        return


def _restore_confirmed(kind, rows, restored, restored_raw):
    if kind == 'mkdir':
        return restored is None
    original = rows[0]['original']
    return (restored is None) == (original is None) and restored_raw == original


def restore(conversation_id, task_id, selected):
    task = workspace_store.get('task', task_id)
    if not task or task['conversation_id'] != conversation_id:
        raise ValueError('Tarefa não encontrada nesta conversa.')
    if task['status'] in _ACTIVE:
        raise ValueError('Aguarde a tarefa terminar antes de desfazer alterações.')
    if not isinstance(selected, list) or not selected or not all(isinstance(item, str) for item in selected):
        raise ValueError('Selecione os arquivos que deseja restaurar.')
    with _connect() as conn:
        known = {row[0] for row in conn.execute('''SELECT DISTINCT path FROM file_undo
            WHERE task_id=? AND conversation_id=?''', (task_id, conversation_id))}
        pending = {row[0] for row in conn.execute('''SELECT DISTINCT path FROM file_undo
            WHERE task_id=? AND conversation_id=? AND state='changed' ORDER BY path''',
            (task_id, conversation_id))}
    if set(selected) - known:
        raise ValueError('A seleção inclui um arquivo que não pertence à tarefa.')
    results = []
    # Later destination edits must be undone before their source move.
    with _connect() as conn:
        order = dict(conn.execute('''SELECT path, max(id) FROM file_undo WHERE task_id=?
            AND conversation_id=? GROUP BY path''', (task_id, conversation_id)))
    for filename in sorted(dict.fromkeys(selected), key=order.get, reverse=True):
        if filename not in pending:
            results.append({'path': filename, 'status': 'unavailable', 'detail': 'Nenhuma alteração restaurável neste caminho.'})
            continue
        try:
            _restore_path(Path(filename), task_id, conversation_id)
        except (operation_guard.FileConflict, Unsupported, FileExistsError) as exc:
            status, detail = 'conflict', str(exc)
        except (OSError, ValueError, sqlite3.Error) as exc:
            status, detail = 'error', str(exc)
        else:
            status, detail = 'restored', ''
        results.append({'path': filename, 'status': status, 'detail': detail})
    by_path = {item['path']: item for item in results}
    return {'task_id': task_id, 'files': [by_path[path] for path in dict.fromkeys(selected)]}
