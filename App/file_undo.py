"""Local preimages of supported task mutations and conflict-aware restoration."""
import contextvars
import json
import os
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
    if not owner or not (name == 'write_file' or name == 'file_ops' and args.get('action') in operation_guard.MUTATIONS):
        yield
        return
    if args.get('dry_run') or not args.get('path'):
        yield
        return
    path = Path(args['path']).absolute()
    if path.parent == Path(workspace_store.DB_PATH).absolute().parent and path.name.startswith(Path(workspace_store.DB_PATH).name):
        yield
        return
    action_id, task_id, cid = owner
    before, original, reason = None, None, None
    try:
        if name == 'file_ops' and args['action'] in {'mkdir', 'move', 'rename'}:
            raise Unsupported('Criação de pastas, movimentação e renomeação ficam fora da restauração.')
        before, original = _snapshot(path)
    except (Unsupported, OSError) as exc:
        reason = str(exc)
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
             'unavailable' if reason else 'pending', original, before, reason)).lastrowid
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
            after, _ = _snapshot(path)
            state, reason = ('changed' if after != before else 'unchanged'), None
        except (Unsupported, OSError, operation_guard.FileConflict) as exc:
            after, state, reason = None, 'unavailable', str(exc)
        with _connect() as conn:
            if state == 'unchanged':
                conn.execute('DELETE FROM file_undo WHERE id=?', (row_id,))
            else:
                conn.execute('UPDATE file_undo SET state=?, after=?, detail=? WHERE id=?',
                             (state, after, reason, row_id))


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
        if any(a['after'] != b['before'] for a, b in zip(rows, rows[1:])):
            raise operation_guard.FileConflict('O arquivo mudou entre operações da tarefa.')
        current, raw = _snapshot(path)
        if current != rows[-1]['after']:
            raise operation_guard.FileConflict('O arquivo mudou depois da tarefa.')
        if not path.parent.is_dir():
            raise operation_guard.FileConflict('A pasta do arquivo não existe mais.')
        ids = [(row['id'],) for row in rows]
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
                _commit(path, original, raw, create=current is None)
        except Exception:
            with _connect() as conn:
                conn.executemany("UPDATE file_undo SET state='changed' WHERE id=?", ids)
            raise
        restored, restored_raw = _snapshot(path)
        if (restored is None) != (original is None) or restored_raw != original:
            raise operation_guard.FileConflict('O estado final da restauração não pôde ser confirmado.')
        with _connect() as conn:
            conn.executemany("UPDATE file_undo SET state='restored', original=NULL WHERE id=?", ids)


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
    for filename in dict.fromkeys(selected):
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
    return {'task_id': task_id, 'files': results}
