"""Pick at most two local skills that may fit one message.

The skill catalog used to ride in the system prompt (~5.7k chars for 28 skills),
so editing any skill file changed the prompt and made the local server re-read
the whole conversation. Instead the harness asks this router for each message
and, when something fits, appends a one-line user-role hint before the request.

A skill's score combines two kinds of evidence:
- lexical: its curated `when:` phrases found in the message (the matching
  skills.suggest uses). One phrase is enough on its own.
- semantic: cosine similarity between the message and the skill's name,
  description and `when:` phrases, counted as the margin above the median
  similarity of all skills. Small talk is vaguely close to everything, so it
  has no margin and routes nothing; short messages skip this part entirely.

Embeddings are optional. The local encoder (the memory system's) answers within
EMBED_TIMEOUT or the message is routed on lexical evidence alone, silently.
Skill vectors are cached per (skill, content hash, encoder) under DATA_DIR.
"""
import hashlib
import json
import math
import re
import statistics
import threading
import time

from tools import skills
from tools.toolkit_support import DATA_DIR

CACHE_PATH = DATA_DIR / 'skill-vectors.json'
MAX_ROUTED = 2
THRESHOLD = 0.6
LEXICAL_FIRST = 0.65     # one matched `when:` phrase routes on its own
LEXICAL_STEP = 0.15      # each further phrase
AGREEMENT = 0.3          # share of the weaker evidence added when both kinds agree
SEMANTIC_FLOOR = 0.55    # a cosine below this is never evidence
SEMANTIC_SPREAD = 0.25   # margin above the median that counts as certain; alone,
                         # a skill needs THRESHOLD of it (0.15) to route
FLAT_BASELINE = 0.45     # stands in for the median when there are fewer than 3 skills
MIN_SEMANTIC_WORDS = 4   # "list the files" is routed on `when:` phrases only
MAX_QUERY_CHARS = 2000
EMBED_TIMEOUT = 2.0      # seconds a message waits for the encoder
RETRY_AFTER = 30.0       # an encoder that failed or stays slow is skipped this long

_lock = threading.Lock()
_vectors = {}            # (name, content hash, encoder) -> unit vector
_loaded_from = None      # cache file already read into _vectors
_inflight = None         # worker still waiting on the encoder
_retry_after = 0.0
_generation = 0          # bumped by reset(); a stale worker's results are dropped


def reset():
    """Forget cached vectors, backoff and any running worker's results."""
    global _loaded_from, _inflight, _retry_after, _generation
    with _lock:
        _vectors.clear()
        _loaded_from = None
        _inflight = None
        _retry_after = 0.0
        _generation += 1


def wait_idle(timeout=None):
    """Wait for a background encoder call to finish; True when none is running."""
    worker = _inflight
    if worker is not None:
        worker.join(timeout)
        return not worker.is_alive()
    return True


def local_embed(text, query=False):
    """The memory system's local encoder; None (no client opened) when none is configured."""
    try:
        from tools.llamacpp_backend.factory import configuration
        if not configuration().get('embedding'):
            return None
    except (OSError, ValueError, KeyError, TypeError):
        return None
    from tools import memory
    return memory._embed(text, query=query)


def _default_encoder():
    from tools import memory
    return memory._encoder_identity()[0]


def _entries(catalog):
    """name/description/when for each skill; reads the file when the catalog has no phrases."""
    items = catalog.get('skills', []) if isinstance(catalog, dict) else list(catalog or ())
    entries = []
    for item in items:
        name = item.get('name') if isinstance(item, dict) else None
        if not isinstance(name, str):
            continue
        if 'when' not in item:
            try:
                item = skills.read(name)
            except (OSError, UnicodeError, ValueError):
                continue
        when = [skills._normalize(str(p)).strip() for p in item.get('when') or ()]
        entries.append({'name': name, 'description': str(item.get('description') or ''),
                        'when': [p for p in when if p]})
    return entries


def _document(entry):
    text = entry['name'].replace('-', ' ').replace('_', ' ') + ': ' + entry['description']
    return text + (' Use when: ' + ', '.join(entry['when']) if entry['when'] else '')


def _unit(vector):
    if not isinstance(vector, (list, tuple)) or not vector:
        return None
    if not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in vector):
        return None
    norm = math.sqrt(math.fsum(x * x for x in vector))
    return tuple(x / norm for x in vector) if norm else None


def _load():
    """Read the vector cache once per path; the caller holds _lock. Bad files are ignored."""
    global _loaded_from
    path = CACHE_PATH
    if _loaded_from == path:
        return
    _loaded_from = path
    try:
        rows = json.loads(path.read_text(encoding='utf-8')).get('entries', [])
        for row in rows:
            key = (row.get('name'), row.get('hash'), row.get('encoder'))
            vector = _unit(row.get('vector'))
            if vector and all(isinstance(part, str) for part in key):
                _vectors.setdefault(key, vector)
    except (OSError, ValueError, TypeError, AttributeError):
        pass


def _save(path, rows):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps({'version': 1, 'entries': rows}), encoding='utf-8')
        temporary.replace(path)
    except OSError:
        pass  # the cache only saves encoder time


def _work(query_text, documents, embed, timeout, generation, outcome):
    """Embed the message, then any skill missing from the cache (runs in a daemon thread)."""
    global _inflight, _retry_after
    query, fresh, failed, last = None, {}, False, 0.0
    path, rows = None, None
    try:
        started = time.monotonic()
        query = _unit(embed(query_text, query=True))
        last = time.monotonic() - started
        if query is not None:
            with _lock:
                _load()
                missing = [(key, doc) for key, doc in documents.items() if key not in _vectors]
            for key, doc in missing:
                started = time.monotonic()
                vector = _unit(embed(doc, query=False))
                last = time.monotonic() - started
                if vector is None or len(vector) != len(query):
                    break  # semantic routing is off for this message; keep what succeeded
                fresh[key] = vector
    except Exception:  # an encoder problem must never reach the conversation
        query, failed = None, True
    with _lock:
        if generation == _generation:
            _vectors.update(fresh)
            # A warm encoder answers well within the wait; a slow or failing one is skipped a while.
            _retry_after = time.monotonic() + RETRY_AFTER if failed or last > timeout / 2 else 0.0
            if fresh:
                current = {(key[0], key[1]) for key in documents}
                path = CACHE_PATH
                rows = [{'name': k[0], 'hash': k[1], 'encoder': k[2], 'vector': [round(x, 6) for x in v]}
                        for k, v in _vectors.items() if (k[0], k[1]) in current]
        outcome.update(query=query, finished=True)
        if _inflight is threading.current_thread():
            _inflight = None
    if rows is not None:
        _save(path, rows)


def _semantic(query_text, entries, embed, encoder, timeout):
    """name -> semantic evidence in [0, 1]; {} when the encoder is unavailable or slow."""
    global _inflight, _retry_after
    documents = {}
    for entry in entries:
        doc = _document(entry)
        documents[(entry['name'], hashlib.sha256(doc.encode('utf-8')).hexdigest()[:16], encoder)] = doc
    outcome = {}
    with _lock:
        if (_inflight is not None and _inflight.is_alive()) or time.monotonic() < _retry_after:
            return {}
        worker = threading.Thread(target=_work, args=(query_text, documents, embed, timeout, _generation, outcome),
                                  daemon=True, name='verna-skill-router')
        _inflight = worker
    worker.start()
    worker.join(timeout)
    with _lock:
        if not outcome.get('finished'):
            _retry_after = time.monotonic() + RETRY_AFTER
            return {}
        query = outcome.get('query')
        vectors = {key[0]: _vectors.get(key) for key in documents}
    if query is None or any(v is None or len(v) != len(query) for v in vectors.values()):
        return {}
    cosines = {name: math.fsum(a * b for a, b in zip(query, vector)) for name, vector in vectors.items()}
    baseline = statistics.median(cosines.values()) if len(cosines) >= 3 else FLAT_BASELINE
    return {name: 0.0 if cosine < SEMANTIC_FLOOR else max(0.0, min(1.0, (cosine - baseline) / SEMANTIC_SPREAD))
            for name, cosine in cosines.items()}


def route(text, catalog, exclude=(), embed=None, *, encoder=None, timeout=EMBED_TIMEOUT):
    """At most MAX_ROUTED (name, score) pairs scoring THRESHOLD or more, best first.

    catalog is skills.catalog() or a list of {name, description[, when]}; entries
    without `when` are read from their skill file. embed(text, query=False)
    returns a vector; None uses the local encoder. encoder names the vector
    space for the cache (default: the memory system's encoder identity).
    """
    plain = skills.message_text(text)
    if not plain.strip():
        return []
    entries = _entries(catalog)
    candidates = [entry for entry in entries if entry['name'] not in exclude]
    if not candidates:
        return []
    semantic = {}
    if len(re.findall(r'\w+', plain)) >= MIN_SEMANTIC_WORDS:
        if embed is None:
            embed, encoder = local_embed, encoder or _default_encoder()
        elif encoder is None:
            encoder = f'custom:{id(embed)}'
        query_text = skills.CODE.sub(' ', text).strip()[:MAX_QUERY_CHARS]
        # Every skill is scored, active ones too, so the median reflects the whole catalog.
        semantic = _semantic(query_text, entries, embed, encoder, timeout)
    routed = []
    for entry in candidates:
        matched = len(skills.when_matches(plain, entry['when']))
        lexical = min(1.0, LEXICAL_FIRST + LEXICAL_STEP * (matched - 1)) if matched else 0.0
        meaning = semantic.get(entry['name'], 0.0)
        score = min(1.0, max(lexical, meaning) + AGREEMENT * min(lexical, meaning))
        if score >= THRESHOLD:
            routed.append((entry['name'], round(score, 3)))
    routed.sort(key=lambda item: -item[1])
    return routed[:MAX_ROUTED]
