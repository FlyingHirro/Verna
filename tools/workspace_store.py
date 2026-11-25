"""Additive desktop workspace storage; independent of legacy conversation data."""
import json
import os
import sqlite3
import time
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from tools.toolkit_support import DATA_DIR
from tools.action_log import redact

DB_PATH = DATA_DIR / 'workspace.sqlite3'
KINDS = {'project', 'task', 'routine', 'summary', 'setting', 'artifact', 'session'}
_MIGRATION_LOCK = threading.Lock()
SCHEMA_VERSION = 2
_WAL_PATHS = set()
# Fields listing() can filter on in SQL. Each has an expression index (schema
# v2), so task lookups by conversation/status no longer parse every record.
FILTER_FIELDS = ('conversation_id', 'status', 'origin', 'ui_request_id')


def _migrate(conn, path, version):
    if version < 1:
        if path.stat().st_size:
            backup = sqlite3.connect(str(path) + '.pre-v1.bak')
            try:
                conn.backup(backup)
            finally:
                backup.close()
        conn.execute('CREATE TABLE IF NOT EXISTS records(kind TEXT,id TEXT,data TEXT,updated REAL,PRIMARY KEY(kind,id))')
        conn.execute('CREATE TABLE IF NOT EXISTS project_chats(conversation_id INTEGER PRIMARY KEY,project_id TEXT)')
    if version < 2:
        conn.execute('CREATE INDEX IF NOT EXISTS records_kind_updated ON records(kind, updated)')
        for field in FILTER_FIELDS:
            conn.execute(f'CREATE INDEX IF NOT EXISTS records_{field} ON records(kind, {_field_sql(field)}, updated)')
    conn.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
    conn.commit()


def _field_sql(field):
    # Must match the indexed expression exactly for SQLite to use the index.
    return f"json_extract(data,'$.{field}')"


@contextmanager
def connect():
    path = Path(DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        # Reading the version is cheap; only a migration takes the process-wide
        # lock (every open used to serialize on it and re-set the journal mode).
        if conn.execute('PRAGMA user_version').fetchone()[0] < SCHEMA_VERSION:
            with _MIGRATION_LOCK:
                version = conn.execute('PRAGMA user_version').fetchone()[0]
                if version < SCHEMA_VERSION:
                    _migrate(conn, path, version)
                    _WAL_PATHS.discard(str(path))
        if str(path) not in _WAL_PATHS:
            conn.execute('PRAGMA journal_mode=WAL')  # Persistent in the file; once per process.
            _WAL_PATHS.add(str(path))
        conn.execute('PRAGMA synchronous=NORMAL')
        with conn:
            yield conn
    finally:
        conn.close()


def save(kind, data, record_id=None):
    if kind not in KINDS or not isinstance(data, dict):
        raise ValueError('Invalid workspace record')
    record_id = str(record_id or uuid.uuid4().hex)
    item = {**data, 'id': record_id, 'updated': time.time()}
    encoded = json.dumps(item, ensure_ascii=False)
    if len(encoded) > 1_000_000:
        raise ValueError('Workspace record too large')
    with connect() as conn:
        conn.execute('INSERT INTO records VALUES(?,?,?,?) ON CONFLICT(kind,id) DO UPDATE SET data=excluded.data,updated=excluded.updated',
                     (kind, record_id, encoded, item['updated']))
    return item


def get(kind, record_id):
    with connect() as conn:
        row = conn.execute('SELECT data FROM records WHERE kind=? AND id=?', (kind, str(record_id))).fetchone()
    return json.loads(row[0]) if row else None


def listing(kind, limit=None, offset=0, **filters):
    """Records newest first. Filters (FILTER_FIELDS) and the limit run in SQL.

    A value that is a set/list/tuple matches any of its items. Tasks are never
    deleted and each holds up to 50 events, so filtering in Python after
    parsing every record grew with the whole history.
    """
    for field in filters:
        if field not in FILTER_FIELDS:
            raise ValueError(f'Unsupported workspace filter: {field}')
    # Without statistics SQLite prefers (kind, updated) to skip the sort and then
    # parses every record's JSON; the field's own index reads only matching rows.
    hint = f' INDEXED BY records_{next(iter(filters))}' if filters else ''
    sql, params = f'SELECT data FROM records{hint} WHERE kind=?', [kind]
    for field, value in filters.items():
        if isinstance(value, (set, frozenset, list, tuple)):
            values = list(value)
            if not values:
                return []
            sql += f' AND {_field_sql(field)} IN ({",".join("?" * len(values))})'
            params.extend(values)
        elif value is None:
            sql += f' AND {_field_sql(field)} IS NULL'
        else:
            sql += f' AND {_field_sql(field)} = ?'
            params.append(value)
    sql += ' ORDER BY updated DESC'
    if limit is not None:
        sql += ' LIMIT ? OFFSET ?'
        params.extend([int(limit), int(offset)])
    with connect() as conn:
        return [json.loads(r[0]) for r in conn.execute(sql, params)]


def delete(kind, record_id):
    with connect() as conn:
        if kind == 'task':
            _discard_undo(conn, 'task_id', str(record_id))
        conn.execute('DELETE FROM records WHERE kind=? AND id=?', (kind, str(record_id)))


def _discard_undo(conn, column, value):
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='file_undo'").fetchone():
        conn.execute('PRAGMA secure_delete=ON')
        if column == 'task_id':
            conn.execute('DELETE FROM file_undo WHERE task_id=?', (value,))
        else:
            conn.execute('DELETE FROM file_undo WHERE conversation_id=?', (value,))


def discard_conversation_undo(conversation_id):
    with connect() as conn:
        _discard_undo(conn, 'conversation_id', int(conversation_id))


def update(kind, record_id, values, expected=None):
    """Atomic partial update so progress events from agents are not overwritten."""
    with connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('SELECT data FROM records WHERE kind=? AND id=?', (kind, str(record_id))).fetchone()
        if not row:
            raise ValueError('Record not found')
        current = json.loads(row[0])
        if expected and any(current.get(key) != value for key, value in expected.items()):
            raise ValueError('O estado mudou; atualize a lista e tente novamente')
        item = {**current, **values, 'id': str(record_id), 'updated': time.time()}
        conn.execute('UPDATE records SET data=?,updated=? WHERE kind=? AND id=?',
                     (json.dumps(item, ensure_ascii=False), item['updated'], kind, str(record_id)))
    return item


def project_for(conversation_id):
    with connect() as conn:
        row = conn.execute('SELECT project_id FROM project_chats WHERE conversation_id=?', (conversation_id,)).fetchone()
    return row[0] if row else None


def assign(conversation_id, project_id):
    if project_id and not get('project', project_id):
        raise ValueError('Project not found')
    with connect() as conn:
        conn.execute('INSERT INTO project_chats VALUES(?,?) ON CONFLICT(conversation_id) DO UPDATE SET project_id=excluded.project_id',
                     (int(conversation_id), project_id or None))


def project_members(conversation_id):
    """Return linked IDs and the target project in one query for scoped retrieval."""
    with connect() as conn:
        links = dict(conn.execute('SELECT conversation_id,project_id FROM project_chats').fetchall())
    target = links.get(conversation_id)
    return links, target


def event(task_id, kind, text, **extra):
    """A bounded, redacted checkpoint. Not an executable tool-call transcript."""
    with connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute("SELECT data FROM records WHERE kind='task' AND id=?", (task_id,)).fetchone()
        if not row:
            return
        task = json.loads(row[0])
        events = task.setdefault('events', [])
        clean = redact({'kind': kind, 'text': str(text)[:4000], 'at': time.time(), **extra})
        if len(json.dumps(clean.get('arguments'))) > 8000:
            clean['arguments'] = {'excerpt': json.dumps(clean['arguments'], ensure_ascii=False)[:7800], 'truncated': True}
        if isinstance(clean.get('result'), str):
            clean['result'] = clean['result'][:8000]
        events.append(clean)
        task['events'] = events[-50:]
        task['step'] = str(text)[:400] if kind != 'tool_result' else task.get('step', '')
        task['updated'] = time.time()
        conn.execute("UPDATE records SET data=?,updated=? WHERE kind='task' AND id=?",
                     (json.dumps(task, ensure_ascii=False), task['updated'], task_id))


def owned_by_live_process(task):
    """Whether another, still running process (e.g. the CLI host) owns this task.

    A process created after the task started is a reused PID, not the owner.
    """
    owner = task.get('owner_pid')
    if not owner or owner == os.getpid():
        return False
    import psutil
    try:
        if not psutil.pid_exists(owner):
            return False
        return psutil.Process(owner).create_time() <= task.get('started', 0)
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False


def interrupt_stale(skip_live_owners=True):
    for task in listing('task', status={'running', 'queued', 'waiting', 'resuming'}):
        if skip_live_owners and owned_by_live_process(task):
            continue
        # A partial, atomic update: a blind save of this snapshot would drop
        # events or a cancel request written since it was read.
        try:
            update('task', task['id'], {'status': 'interrupted'}, expected={'status': task.get('status')})
        except ValueError:
            pass  # It changed meanwhile; its new state stands.


REFERENCE_TEXT_CHARS = 4000
REFERENCE_TOTAL_CHARS = 12000
REFERENCE_TEXT_SUFFIXES = {'.txt', '.md', '.json', '.yaml', '.yml', '.csv',
                           '.py', '.js', '.ts', '.html', '.css', '.toml', '.ini', '.rst'}


def project_reference_path(name, folder=''):
    """Resolve saved and manually entered references against their project."""
    path = Path(name).expanduser()
    if not path.is_absolute() and folder:
        path = Path(folder).expanduser() / path
    return path.resolve()


def project_context(conversation_id):
    project = get('project', project_for(conversation_id))
    if not project:
        return ''
    context = {'name': project['name'], 'folder': project.get('folder', ''),
               'instructions': project.get('instructions', '')[:10000], 'references': []}
    budget = REFERENCE_TOTAL_CHARS
    for name in project.get('files', [])[:30]:
        entry = {'path': str(name)}
        try:
            path = project_reference_path(name, context['folder'])
            entry['path'] = str(path)
            entry['size_bytes'] = path.stat().st_size
            if not path.is_file():
                entry['status'] = 'not_a_file'
            elif path.suffix.lower() not in REFERENCE_TEXT_SUFFIXES:
                entry.update(status='metadata_only', reason='Use a suitable file tool to inspect this format.')
            elif not budget:
                entry.update(status='budget_exhausted', truncated=True, next_offset=0,
                             next_call={'tool': 'file_ops', 'arguments': {
                                 'action': 'read', 'path': str(path), 'offset': 0}})
            else:
                from tools.text_reader import read_text_page
                page = read_text_page(path, {'max_chars': min(REFERENCE_TEXT_CHARS, budget)})
                entry.update(page, status='excerpt' if page['truncated'] else 'complete')
                budget -= len(page['text'])
                if page['truncated']:
                    entry['next_call'] = {'tool': 'file_ops', 'arguments': {
                        'action': 'read', 'path': str(path), 'offset': page['next_offset']}}
        except (OSError, ValueError, TypeError) as exc:
            entry.update(status='unavailable', error=str(exc))
        context['references'].append(entry)
    return json.dumps(context, ensure_ascii=False)
