"""Persistent reminders, schedules and leased delivery; preserves the legacy table."""
import math
import os
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo
from tools.toolkit_support import schema, prop, result

from tools.toolkit_support import DATA_DIR

# Lives in DATA_DIR; the old file beside the code is adopted once.
LEGACY_DB_PATH = os.path.join(os.path.dirname(__file__), "reminders.db")
DEFAULT_DB_PATH = str(DATA_DIR / "reminders.db")
DB_PATH = DEFAULT_DB_PATH
_MIGRATED = set()
DEFAULT_ZONE = os.environ.get("VERNA_TIMEZONE", "America/Cuiaba")
SCHEMA = schema("reminders", (
    "Create reminders only when the user asks. Notifications run while the Verna app is open "
    "(including minimized); overdue reminders notify when it reopens. Use em_segundos for a delay, "
    "or an exact ISO date AND time in quando. Do not guess a time for vague dates: ask. "
    "Repeats are fixed intervals in minutes. Unscheduled notes have no notification. "
    "Supports adicionar/listar/concluir/remover/adiar/agendar. Never use memory for reminders."
), {
    "acao": prop(enum=["adicionar", "listar", "concluir", "remover", "adiar", "agendar"]),
    "texto": prop(description="Reminder text for adicionar."),
    "quando": prop(description="Exact ISO date/time, e.g. 2026-10-16T09:00:00-04:00. Without offset uses timezone."),
    "em_segundos": prop("number", description="Delay from now. Use instead of quando.", minimum=1),
    "timezone": prop(description="IANA timezone; default America/Cuiaba."),
    "repetir_minutos": prop("integer", description="Fixed repeat interval; 0 = one-time, 1440 = every 24 hours.", minimum=0),
    "id": prop("integer", description="Required for concluir/remover/adiar/agendar."),
}, ["acao"])


@contextmanager
def _conectar():
    if DB_PATH == DEFAULT_DB_PATH and not os.path.exists(DB_PATH):
        from tools.data_location import adopt_legacy_database
        adopt_legacy_database(LEGACY_DB_PATH, DB_PATH)
    os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        # The write lock makes migration safe against a scheduler/tool race.
        conn.execute("BEGIN IMMEDIATE")
        if DB_PATH in _MIGRATED and conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='reminders'").fetchone():
            yield conn  # Schema already current in this process: skip the DDL and table_info.
            conn.commit()
            return
        conn.execute("""CREATE TABLE IF NOT EXISTS reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT, texto TEXT NOT NULL, quando TEXT,
            concluido INTEGER NOT NULL DEFAULT 0, criado_em REAL NOT NULL)""")
        columns = {r[1] for r in conn.execute("PRAGMA table_info(reminders)")}
        additions = {"due_at": "REAL", "timezone": "TEXT", "repeat_seconds": "INTEGER NOT NULL DEFAULT 0",
                     "notified_at": "REAL", "claim_token": "TEXT", "lease_until": "REAL",
                     "last_error": "TEXT", "delivery": "TEXT"}
        for name, definition in additions.items():
            if name not in columns:
                conn.execute(f"ALTER TABLE reminders ADD COLUMN {name} {definition}")
        _MIGRATED.add(DB_PATH)
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _schedule(args, now):
    zone = str(args.get("timezone") or DEFAULT_ZONE)
    tz = ZoneInfo(zone)
    when, delay = args.get("quando"), args.get("em_segundos")
    if when and delay is not None:
        raise ValueError("Use quando OR em_segundos, not both.")
    if delay is not None:
        seconds = float(delay)
        if not math.isfinite(seconds) or not 1 <= seconds <= 315_360_000:
            raise ValueError("em_segundos must be between 1 and 315360000.")
        due = now + seconds
    elif when:
        if not re.match(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", str(when)):
            raise ValueError("quando needs an exact ISO date and time; ask the user for a missing time.")
        dt = datetime.fromisoformat(str(when))
        if dt.tzinfo is None:
            local = dt.replace(tzinfo=tz)
            if datetime.fromtimestamp(local.timestamp(), tz).replace(tzinfo=None) != dt:
                raise ValueError("This local time does not exist due to a clock change.")
            if local.utcoffset() != local.replace(fold=1).utcoffset():
                raise ValueError("Ambiguous local time; supply an explicit UTC offset.")
            dt = local
        due = dt.timestamp()
        if due <= now:
            raise ValueError("The requested time is in the past; use a future time.")
    else:
        return None, zone, None
    return due, zone, datetime.fromtimestamp(due, tz).isoformat(timespec="seconds")


def list_reminders(include_done=False):
    with _conectar() as conn:
        rows = conn.execute("SELECT * FROM reminders" + ("" if include_done else " WHERE concluido=0") +
                            " ORDER BY due_at IS NULL,due_at,id").fetchall()
    items = []
    for row in rows:
        item = dict(row)
        for key in ("claim_token", "lease_until"):
            item.pop(key, None)
        item["scheduled_for"] = (datetime.fromtimestamp(item["due_at"], ZoneInfo(item["timezone"] or DEFAULT_ZONE)).isoformat(timespec="seconds")
                                  if item["due_at"] is not None else None)
        items.append(item)
    return items


def run(args):
    action = args.get("acao")
    now = time.time()
    if action == "listar":
        return result({"reminders": list_reminders(), "notifications": "While Verna is open; overdue alerts resume on reopen."})
    if action == "adicionar":
        text = str(args.get("texto") or "").strip()
        if not text or len(text) > 4000:
            raise ValueError("texto must contain 1..4000 characters.")
        due, zone, when = _schedule(args, now)
        repeat = _repeat(args)
        if repeat and due is None:
            raise ValueError("A repeating reminder needs quando or em_segundos.")
        with _conectar() as conn:
            rid = conn.execute("INSERT INTO reminders(texto,quando,criado_em,due_at,timezone,repeat_seconds) VALUES(?,?,?,?,?,?)",
                               (text, when, now, due, zone, repeat)).lastrowid
        return result({"created": rid, "scheduled_for": when, "notification_scheduled": due is not None,
                       "repeat_minutes": repeat // 60, "note": "Notifications require the Verna app to be open."})
    if action not in {"concluir", "remover", "adiar", "agendar"}:
        raise ValueError("Unknown reminder action.")
    rid = args.get("id")
    if type(rid) is not int or rid <= 0:
        raise ValueError("id must be a positive integer.")
    with _conectar() as conn:
        row = conn.execute("SELECT * FROM reminders WHERE id=?", (rid,)).fetchone()
        if not row:
            raise ValueError(f"Reminder #{rid} not found.")
        if action == "remover":
            conn.execute("DELETE FROM reminders WHERE id=?", (rid,))
        elif action == "concluir":
            conn.execute("UPDATE reminders SET concluido=1,claim_token=NULL,lease_until=NULL WHERE id=?", (rid,))
        else:
            if row["concluido"]:
                raise ValueError("This reminder is already completed.")
            schedule_args = {**args, "timezone": args.get("timezone") or row["timezone"] or DEFAULT_ZONE}
            due, zone, when = _schedule(schedule_args, now)
            if due is None:
                raise ValueError("Supply quando or em_segundos to schedule/snooze.")
            repeat = _repeat(args) if "repetir_minutos" in args else row["repeat_seconds"]
            conn.execute("""UPDATE reminders SET due_at=?,quando=?,timezone=?,repeat_seconds=?,notified_at=NULL,
                claim_token=NULL,lease_until=NULL,last_error=NULL,delivery=NULL WHERE id=?""", (due, when, zone, repeat, rid))
    return result({"action": action, "id": rid})


def _repeat(args):
    value = args.get("repetir_minutos", 0)
    if type(value) is not int or not 0 <= value <= 525600:
        raise ValueError("repetir_minutos must be an integer between 0 and 525600.")
    return value * 60


def claim_due(now=None):
    now = time.time() if now is None else now
    with _conectar() as conn:
        row = conn.execute("""SELECT * FROM reminders WHERE concluido=0 AND due_at<=?
            AND (notified_at IS NULL OR repeat_seconds>0) AND (lease_until IS NULL OR lease_until<=?)
            ORDER BY due_at,id LIMIT 1""", (now, now)).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["claim_token"] = uuid.uuid4().hex
        conn.execute("UPDATE reminders SET claim_token=?,lease_until=? WHERE id=?", (item["claim_token"], now + 120, item["id"]))
    return item


def finish_delivery(item, delivery=None, error=None, now=None):
    now = time.time() if now is None else now
    with _conectar() as conn:
        if error:
            conn.execute("UPDATE reminders SET claim_token=NULL,lease_until=?,last_error=? WHERE id=? AND claim_token=?",
                         (now + 60, str(error)[:2000], item["id"], item["claim_token"]))
        else:
            due = item["due_at"]
            repeat = item["repeat_seconds"]
            if repeat:
                due += (math.floor((now - due) / repeat) + 1) * repeat
            conn.execute("""UPDATE reminders SET due_at=?,notified_at=?,claim_token=NULL,lease_until=NULL,
                last_error=NULL,delivery=? WHERE id=? AND claim_token=? AND concluido=0""",
                (due, now, delivery, item["id"], item["claim_token"]))
