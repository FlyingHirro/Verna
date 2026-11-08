"""Additive desktop workspace storage; independent of legacy conversation data."""
import json
import sqlite3
import time
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from tools.toolkit_support import DATA_DIR
from tools.action_log import redact

DB_PATH = DATA_DIR / 'workspace.sqlite3'
KINDS = {'project', 'task', 'routine', 'summary', 'setting', 'artifact'}
_MIGRATION_LOCK = threading.Lock()


@contextmanager
def connect():
    path = Path(DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        with _MIGRATION_LOCK:
            version = conn.execute('PRAGMA user_version').fetchone()[0]
            if version < 1:
                if path.stat().st_size:
                    backup = sqlite3.connect(str(path) + '.pre-v1.bak')
                    try:
                        conn.backup(backup)
                    finally:
                        backup.close()
                conn.execute('CREATE TABLE IF NOT EXISTS records(kind TEXT,id TEXT,data TEXT,updated REAL,PRIMARY KEY(kind,id))')
                conn.execute('CREATE TABLE IF NOT EXISTS project_chats(conversation_id INTEGER PRIMARY KEY,project_id TEXT)')
                conn.execute('PRAGMA user_version=1')
                conn.commit()
            conn.execute('PRAGMA journal_mode=WAL')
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


def listing(kind):
    with connect() as conn:
        return [json.loads(r[0]) for r in conn.execute('SELECT data FROM records WHERE kind=? ORDER BY updated DESC', (kind,))]


def delete(kind, record_id):
    with connect() as conn:
        conn.execute('DELETE FROM records WHERE kind=? AND id=?', (kind, str(record_id)))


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


def same_project(left, right):
    return project_for(left) == project_for(right)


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


def interrupt_stale():
    for task in listing('task'):
        if task.get('status') in {'running', 'queued', 'waiting', 'resuming'}:
            save('task', {**task, 'status': 'interrupted'}, task['id'])


def project_context(conversation_id):
    project = get('project', project_for(conversation_id))
    if not project:
        return ''
    context = {'name': project['name'], 'folder': project.get('folder', ''),
               'instructions': project.get('instructions', '')[:10000], 'references': []}
    budget = 12000
    for name in project.get('files', [])[:30]:
        path = Path(name)
        entry = {'path': str(path)}
        if path.is_file() and path.suffix.lower() in {'.txt', '.md', '.json', '.yaml', '.yml', '.csv'} and path.stat().st_size <= min(4000, budget):
            entry['text'] = path.read_text(encoding='utf-8', errors='replace')
            budget -= len(entry['text'])
        context['references'].append(entry)
    return json.dumps(context, ensure_ascii=False)
