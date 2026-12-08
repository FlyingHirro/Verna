"""Persistent SQLite key/value memories with local embeddings and lexical fallback."""
import json
import math
import os
import re
import sqlite3
import time
from contextlib import contextmanager
from tools.inference_support import inference_client, INFERENCE_ERRORS
from tools.toolkit_support import schema, prop, result, DATA_DIR

DB_PATH = DATA_DIR / "memory.sqlite3"
from tools.model_config import EMBED_MODEL
_retry_after = 0
SCHEMA = schema("memory", "Persistent personal memory across sessions. Proactively set stable facts, names, emails and preferences explicitly provided by the user; search when unsure. Never store passwords/tokens or infer facts. Supports set/get/search/list/delete/reindex. Semantic search uses the configured local embedding model; lexical fallback when unavailable.", {
    "action": prop(enum=["set", "get", "search", "list", "delete", "reindex"]),
    "key": prop(), "value": prop(description="Fact or preference in plain text"), "query": prop(),
    "limit": prop("integer"),
}, ["action"])


@contextmanager
def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE IF NOT EXISTS memories (key TEXT PRIMARY KEY, value TEXT NOT NULL, vector TEXT, model TEXT, updated REAL NOT NULL)")
        with conn:
            yield conn
    finally:
        conn.close()


def embeddings_available():
    """Embeddings need the llama.cpp runtime and an embedding model. Without them every
    attempt fails, so memory runs keyword-only instead of trying (and logging a failure)
    on each search."""
    try:
        from tools.llamacpp_backend.factory import configuration, backend_required
        config = configuration()
    except (OSError, ValueError, KeyError, ImportError):
        return False
    return bool(config.get('executable') and config.get('embedding')
                and (config.get('backend') or not backend_required()))


def mode():
    """One word for status lines: how memory search ranks results right now."""
    return "semantic" if embeddings_available() else "keyword only"


def _embed(text, query=False):
    global _retry_after
    if time.monotonic() < _retry_after or not embeddings_available():
        return None
    prefix = "search_query: " if query else "search_document: "
    try:
        with inference_client(timeout=20, connect_timeout=3) as client:
            vector = client.embed(model=EMBED_MODEL, input=prefix + text).embeddings[0]
        if not vector or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in vector):
            raise ValueError("invalid embedding")
        return vector
    except (*INFERENCE_ERRORS, KeyError, IndexError, TypeError):
        _retry_after = time.monotonic() + 60
        return None


def _cosine(a, b):
    if len(a) != len(b):
        return 0
    denominator = math.sqrt(sum(x*x for x in a) * sum(y*y for y in b))
    return sum(x*y for x, y in zip(a, b)) / denominator if denominator else 0


# Decoded, unit-normalized vectors keyed by (key, updated, model): search runs on
# every turn and re-parsed every stored vector's JSON before scoring.
_VECTOR_CACHE = {}


def _unit_vector(row):
    cache_key = (row["key"], row["updated"], row["model"])
    vector = _VECTOR_CACHE.get(cache_key)
    if vector is None:
        values = json.loads(row["vector"])
        norm = math.sqrt(math.fsum(x * x for x in values))
        vector = tuple(x / norm for x in values) if norm else ()
        if len(_VECTOR_CACHE) > 20000:
            _VECTOR_CACHE.clear()
        _VECTOR_CACHE[cache_key] = vector
    return vector


def _encoder_identity():
    """Bind vectors to GGUF bytes, so switching encoders cannot mix spaces."""
    try:
        from tools.llamacpp_backend.factory import configuration
        encoder=configuration().get('embedding',{})
        identity=encoder.get('model_sha256') or encoder.get('alias') or EMBED_MODEL
        return identity, set(encoder.get('legacy_aliases',[])) - {None}
    except (OSError,ValueError,KeyError):
        return EMBED_MODEL,set()


def search(query, limit=5):
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM memories ORDER BY updated DESC LIMIT 10000").fetchall()
    if not rows:
        return {"mode": "empty", "memories": []}
    identity,legacy = _encoder_identity()
    vector = _embed(query, query=True)
    if _encoder_identity()[0] != identity:vector=None
    words = set(re.findall(r"\w+", query.casefold()))
    query_unit = None
    if vector:
        norm = math.sqrt(math.fsum(x * x for x in vector))
        query_unit = tuple(x / norm for x in vector) if norm else None
    models = {identity} | legacy
    ranked = []
    for row in rows:
        terms = set(re.findall(r"\w+", (row["key"] + " " + row["value"]).casefold()))
        lexical = len(words & terms) / max(1, len(words))
        semantic = 0
        if query_unit and row["vector"] and row["model"] in models:
            stored = _unit_vector(row)
            if len(stored) == len(query_unit):
                semantic = math.sumprod(query_unit, stored)
        score = max(semantic, lexical)
        if score > 0:
            ranked.append({"key": row["key"], "value": row["value"], "score": round(score, 4)})
    ranked.sort(key=lambda x: x["score"], reverse=True)
    return {"mode": "semantic+lexical" if vector else "lexical", "memories": ranked[:limit]}


def run(args):
    action = args["action"]
    limit = max(1, min(100, int(args.get("limit", 10))))
    key = str(args.get("key", "")).strip()
    if action in {"set", "get", "delete"} and not 0 < len(key) <= 200:
        raise ValueError("key must contain 1..200 characters")
    if action == "set":
        value = str(args.get("value", "")).strip()
        if not 0 < len(value) <= 10000:
            raise ValueError("value must contain 1..10000 characters")
        identity,_ = _encoder_identity()
        vector = _embed(key + " " + value)
        if _encoder_identity()[0] != identity:vector=None
        with _connect() as conn:
            conn.execute("INSERT INTO memories VALUES (?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value, vector=excluded.vector, model=excluded.model, updated=excluded.updated",
                         (key, value, json.dumps(vector) if vector else None, identity if vector else None, time.time()))
        return result({"saved": key, "indexed": bool(vector), "note": "" if vector else ("Saved locally; embedding failed, run reindex later." if embeddings_available() else "Saved; memory search is keyword only until llama.cpp embeddings are set up (verna --setup), then run reindex.")})
    if action == "search":
        query = str(args.get("query", "")).strip()
        if not query:
            raise ValueError("query required")
        return result(search(query, limit))
    if action == "reindex":
        identity,_ = _encoder_identity()
        with _connect() as conn:
            rows = conn.execute("SELECT key,value FROM memories WHERE vector IS NULL OR model IS NULL OR model != ? LIMIT ?", (identity, limit)).fetchall()
        done = 0
        for row in rows:
            vector = _embed(row["key"] + " " + row["value"])
            if vector is None or _encoder_identity()[0] != identity:
                break
            with _connect() as conn:
                done += conn.execute("UPDATE memories SET vector=?,model=? WHERE key=? AND value=?", (json.dumps(vector), identity, row["key"], row["value"])).rowcount
        return result({"indexed": done, "requested": len(rows)})
    with _connect() as conn:
        if action == "get":
            row = conn.execute("SELECT key,value,updated FROM memories WHERE key=?", (key,)).fetchone()
            return result(dict(row) if row else {"found": False})
        if action == "list":
            return result([dict(r) for r in conn.execute("SELECT key,value,updated FROM memories ORDER BY updated DESC LIMIT ?", (limit,))])
        if action == "delete":
            return result({"deleted": conn.execute("DELETE FROM memories WHERE key=?", (key,)).rowcount > 0})
    raise ValueError("unknown action")
