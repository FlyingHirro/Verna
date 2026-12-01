"""Why the server re-read the prompt: compare a conversation's consecutive model requests.

A local server keeps the last prompt it read and reuses the longest identical start of the
next one. A pure append (the previous request plus the model's reply and new messages) is
cheap; anything that changes an earlier part forces a re-read from that point, which costs
minutes on a 50k-token conversation at a few hundred tokens/s of prefill.

``fingerprint`` keeps a cheap digest of one wire request (a hash per message, plus hashes of
the tool list and the thinking setting); ``attribute`` names the first difference between two
fingerprints in a few words; ``round_stats`` turns a stream's final chunk into the numbers of
the core's ``'round'`` event. Pure functions, no I/O.
"""
import hashlib
import json

NEW = 'new conversation'
SYSTEM = 'system prompt changed'
TOOLS = 'tool list changed'
THINK = 'thinking setting changed'
TRIMMED = 'history trimmed (compaction)'
DROPPED = 'server dropped its cache'


def _plain(value):
    """json.dumps fallback: images (bytes) by their own hash instead of a megabyte repr."""
    if isinstance(value, (bytes, bytearray)):
        return hashlib.blake2b(value, digest_size=8).hexdigest()
    return str(value)


def _digest(value) -> str:
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, default=_plain)
    return hashlib.blake2b(text.encode('utf-8'), digest_size=8).hexdigest()


def fingerprint(messages, tools=None, think=None) -> dict:
    """Digest of one wire request. Keys starting with '_' are Verna's own bookkeeping, never
    sent to the server, so they do not count."""
    return {
        'messages': [(str(m.get('role') or '?'),
                      _digest({k: v for k, v in m.items() if not str(k).startswith('_')}))
                     for m in messages or () if isinstance(m, dict)],
        'tools': _digest(tools or []),
        'think': repr(think),
    }


def attribute(previous, current):
    """None when ``current`` only appends to ``previous`` (or repeats it); else why the
    prompt start changed, in the order the server reads it: system prompt, tools, thinking,
    then the conversation. Message positions are 1-based (the system prompt is #1)."""
    if previous is None:
        return NEW
    old, new = previous['messages'], current['messages']
    first = next((i for i, (a, b) in enumerate(zip(old, new)) if a != b), None)
    if first == 0 and old[0][0] == new[0][0] == 'system':
        return SYSTEM
    if previous['tools'] != current['tools']:
        return TOOLS
    if previous['think'] != current['think']:
        return THINK
    if first is None:
        return None  # A pure append, the same request again, or a shorter one with the same start.
    later = {}
    for index in range(first, len(old)):
        later.setdefault(old[index][1], index)
    for position in range(first, len(new)):
        found = later.get(new[position][1])
        if found is not None:
            # More old messages were removed before this one than new ones were put in.
            return TRIMMED if found > position else _rewritten(first, new)
    return TRIMMED if len(new) < len(old) else _rewritten(first, new)


def _rewritten(index, messages) -> str:
    return f'earlier message rewritten (#{index + 1}, {messages[index][0]})'


def dropped(cached, previous_prompt):
    """The prompt start did not change, yet the server reused less than half of what it read
    last time: it lost its cache (another conversation, a side request, a restart)."""
    if not isinstance(cached, int) or not isinstance(previous_prompt, int) or previous_prompt <= 0:
        return None
    return DROPPED if cached < previous_prompt // 2 else None


def _seconds(nanoseconds):
    return nanoseconds / 1e9 if isinstance(nanoseconds, (int, float)) and nanoseconds >= 0 else None


def _count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def round_stats(body, total_seconds, previous, current, previous_prompt=None) -> dict:
    """The ``'round'`` event's fields from a stream's final chunk (unknown values are None)."""
    cached = _count(body.get('prompt_cached_tokens'))
    miss = attribute(previous, current)
    if miss is None:
        miss = dropped(cached, previous_prompt)
    return {
        'prompt_tokens': _count(body.get('prompt_eval_count')),
        'cached_tokens': cached,
        'generated_tokens': _count(body.get('eval_count')),
        'prefill_seconds': _seconds(body.get('prompt_eval_duration')),
        'decode_seconds': _seconds(body.get('eval_duration')),
        'total_seconds': round(float(total_seconds), 3),
        'cache_miss': miss,
    }
