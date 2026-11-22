"""Bounded local request metadata. Prompts, responses and credentials are never stored."""
import json
import sqlite3
import threading
from contextlib import closing
from tools.toolkit_support import DATA_DIR

DB_PATH = DATA_DIR / 'inference-requests.sqlite3'
_migration_lock = threading.Lock()


def _prepare_store():
    """Copy the old SQLite store once, including its WAL, without losing history."""
    with _migration_lock:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        legacy = DB_PATH.with_name('ollama-requests.sqlite3')
        if not DB_PATH.exists() and legacy.is_file():
            with closing(sqlite3.connect(legacy, timeout=2)) as source, closing(sqlite3.connect(DB_PATH, timeout=2)) as target:
                source.backup(target)


def record(entry):
    try:
        _prepare_store()
        with closing(sqlite3.connect(DB_PATH, timeout=2)) as conn, conn:
            conn.execute('CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY, request_id TEXT, metadata TEXT NOT NULL)')
            conn.execute('INSERT INTO requests(request_id,metadata) VALUES(?,?)', (entry['request_id'], json.dumps(entry, ensure_ascii=False)))
            conn.execute('DELETE FROM requests WHERE id <= (SELECT MAX(id)-5000 FROM requests)')
    except (OSError, sqlite3.Error):
        pass


def recent(limit=20):
    try:
        _prepare_store()
        if not DB_PATH.is_file():return []
        with closing(sqlite3.connect(DB_PATH, timeout=2)) as conn:
            return [json.loads(r[0]) for r in conn.execute('SELECT metadata FROM requests ORDER BY id DESC LIMIT ?', (max(1, min(100, int(limit))),))]
    except (OSError, sqlite3.Error):
        return []
