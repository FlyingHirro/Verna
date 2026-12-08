"""Local audit of actual tool invocations. Not exposed as a model tool."""
import json
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from tools.toolkit_support import DATA_DIR

DB_PATH = DATA_DIR / "actions.sqlite3"
SESSION = uuid.uuid4().hex
MAX_TEXT = 100_000
_SECRET_KEY = re.compile(r"password|passwd|senha|segredo|secret|token|authorization|api[_-]?key|cookie", re.I)
_SECRET_TEXT = re.compile(r"(?i)(Bearer\s+)[\w.\-]+|((?:access_token|refresh_token|client_secret|api_key|password|senha|segredo)[\"']?\s*[:=]\s*[\"']?)([^\s\"'&,}]+)")


def redact(value):
    if isinstance(value, dict):
        return {str(k): "[redacted]" if _SECRET_KEY.search(str(k)) else redact(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return _SECRET_TEXT.sub(lambda m: (m.group(1) or m.group(2)) + "[redacted]", value)
    return value


def _text(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            pass
    value = redact(value)
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text[:MAX_TEXT] + ("\n[truncated]" if len(text) > MAX_TEXT else "")


_READY = set()
_PREPARE_LOCK = threading.Lock()  # Two threads creating a fresh log raced on the WAL switch.


def _prepare(conn):
    """Schema, indexes and WAL once per database file per process.

    Every tool call writes twice (begin/finish); in rollback-journal mode each
    was a full fsync and long readers blocked them. Listing a conversation's
    actions and recovering interrupted ones scanned the whole table.
    """
    conn.execute("""CREATE TABLE IF NOT EXISTS actions (
        id INTEGER PRIMARY KEY, session TEXT NOT NULL, conversation_id INTEGER,
        agent TEXT NOT NULL, tool TEXT NOT NULL, arguments TEXT NOT NULL,
        result TEXT, status TEXT NOT NULL, started REAL NOT NULL, finished REAL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS actions_conversation ON actions(conversation_id, id)")
    conn.execute("CREATE INDEX IF NOT EXISTS actions_status ON actions(status, session)")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.commit()


@contextmanager
def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        key = str(DB_PATH)
        # sqlite_master is cheap to read and catches a file replaced while running.
        if key not in _READY or conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='actions'").fetchone() is None:
            with _PREPARE_LOCK:
                _prepare(conn)
                _READY.add(key)
        conn.execute("PRAGMA synchronous=NORMAL")
        with conn:
            yield conn
    finally:
        conn.close()


def begin(tool, arguments, conversation_id=None, agent="parent"):
    with _connect() as conn:
        return conn.execute(
            "INSERT INTO actions(session,conversation_id,agent,tool,arguments,status,started) VALUES(?,?,?,?,?,'started',?)",
            (SESSION, conversation_id, agent, tool, _text(arguments), time.time()),
        ).lastrowid


def outcome(result):
    """Returned is deliberately not a claim that an external action succeeded."""
    from tools.tool_result import normalize
    normalized = normalize(result)
    if normalized['status'] != 'ok':
        return normalized['status']
    return 'returned'


def finish(action_id, result, status=None):
    with _connect() as conn:
        conn.execute("UPDATE actions SET result=?,status=?,finished=? WHERE id=?",
                     (_text(result), status or outcome(result), time.time(), action_id))


def list_actions(conversation_id=None, before=None, limit=50):
    clauses, params = [], []
    if conversation_id is not None:
        clauses.append("conversation_id=?")
        params.append(int(conversation_id))
    if before is not None:
        clauses.append("id<?")
        params.append(int(before))
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    params.append(max(1, min(100, int(limit))))
    with _connect() as conn:
        return [dict(row) for row in conn.execute(
            "SELECT * FROM actions" + where + " ORDER BY id DESC LIMIT ?", params)]


def close_session():
    with _connect() as conn:
        conn.execute("UPDATE actions SET status='interrupted',finished=? WHERE session=? AND status='started'",
                     (time.time(), SESSION))


def recover_interrupted():
    """Mark results missing from an older application session; never execute tools."""
    with _connect() as conn:
        return conn.execute("UPDATE actions SET status='interrupted',finished=? WHERE session!=? AND status='started'",
                            (time.time(), SESSION)).rowcount
