"""
tools/notes.py

Simple persistent memory for Verna: save short notes and recall them later
in the same or a future session. Backed by a local SQLite file so it
survives restarts.

Three tools live here: save_note, get_notes, list_notes.
"""

import os
import sqlite3
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "verna_notes.db")


def _connect():
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    return conn


# --- save_note ---------------------------------------------------------------

SCHEMA_SAVE = {
    "type": "function",
    "function": {
        "name": "save_note",
        "description": (
            "Save a short note or fact to remember for later — e.g. something "
            "Hiro explicitly asks you to remember, a reminder, or a personal "
            "detail he shares. Do NOT use this to store general knowledge or "
            "search results; it's only for things specific to Hiro/this project."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "content": {
                    "type": "string",
                    "description": "The note text to save",
                }
            },
            "required": ["content"],
        },
    },
}


def run_save_note(args: dict) -> str:
    content = str(args.get("content", "")).strip()
    if not content:
        return "Error: no content provided"

    conn = _connect()
    try:
        conn.execute(
            "INSERT INTO notes (content, created_at) VALUES (?, ?)",
            (content, datetime.now().isoformat(timespec="seconds")),
        )
        conn.commit()
    finally:
        conn.close()

    return f"Saved: \"{content}\""


# --- get_notes (search) -------------------------------------------------------

SCHEMA_GET = {
    "type": "function",
    "function": {
        "name": "get_notes",
        "description": "Search saved notes for a keyword or topic.",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Keyword or phrase to search for in saved notes",
                }
            },
            "required": ["query"],
        },
    },
}


def run_get_notes(args: dict) -> str:
    query = str(args.get("query", "")).strip()
    if not query:
        return "Error: no query provided"

    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT content, created_at FROM notes WHERE content LIKE ? ORDER BY id DESC LIMIT 10",
            (f"%{query}%",),
        ).fetchall()
    finally:
        conn.close()

    if not rows:
        return f"No notes found matching '{query}'"

    return "\n".join(f"- {content} ({created_at})" for content, created_at in rows)


# --- list_notes ----------------------------------------------------------------

SCHEMA_LIST = {
    "type": "function",
    "function": {
        "name": "list_notes",
        "description": "List the most recently saved notes.",
        "parameters": {
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "description": "How many recent notes to return (default 10)",
                }
            },
            "required": [],
        },
    },
}


def run_list_notes(args: dict) -> str:
    limit = args.get("limit") or 10
    try:
        limit = max(1, min(int(limit), 50))
    except (TypeError, ValueError):
        limit = 10

    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT content, created_at FROM notes ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    finally:
        conn.close()

    if not rows:
        return "No notes saved yet"

    return "\n".join(f"- {content} ({created_at})" for content, created_at in rows)


# --- multi-tool registration ---------------------------------------------------

SCHEMAS = [SCHEMA_SAVE, SCHEMA_GET, SCHEMA_LIST]
DISPATCH = {
    "save_note": run_save_note,
    "get_notes": run_get_notes,
    "list_notes": run_list_notes,
}