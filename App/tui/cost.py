"""The cost cockpit's text: what the core's ``'round'`` events say about each model round
(prompt, cached and generated tokens, prefill/decode/total seconds, why the prompt start was
re-read), for the status bar, the side panel's 'cost' section and ``/cost``.

A round here is the event's data plus ``turn`` and ``round`` (1-based, numbered by the app).
"""
FIELDS = ('prompt_tokens', 'cached_tokens', 'generated_tokens', 'prefill_seconds', 'decode_seconds',
          'total_seconds', 'cache_miss')
COLUMNS = ('Turn', 'Round', 'Prompt', 'Cached', 'Generated', 'Prefill', 'Decode', 'Seconds', 'Cache miss')
NONE = '—'


def _count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None


def from_event(data: dict, turn: int, index: int) -> dict:
    """A round from a ``'round'`` event's data: known fields only, wrong types as None."""
    item = {'turn': turn, 'round': index}
    for name in FIELDS:
        value = data.get(name)
        if name == 'cache_miss':
            item[name] = str(value) if value else None
        elif name.endswith('_tokens'):
            item[name] = _count(value)
        else:
            item[name] = _number(value)
    return item


def short(tokens) -> str:
    """950 -> '950', 2000 -> '2k', 12400 -> '12.4k'; unknown -> '—'."""
    if not isinstance(tokens, int):
        return NONE
    if tokens < 1000:
        return str(tokens)
    return f'{tokens / 1000:.1f}'.rstrip('0').rstrip('.') + 'k'


def seconds(value, unit='') -> str:
    return f'{value:.1f}{unit}' if isinstance(value, (int, float)) else NONE


def cached_share(item: dict):
    """The share of the prompt the server reused, in whole percent, or None when unknown."""
    prompt, cached = _count(item.get('prompt_tokens')), _count(item.get('cached_tokens'))
    if prompt is None or cached is None or prompt <= 0:
        return None
    return round(100 * min(cached, prompt) / prompt)


def duration(value) -> str:
    """24.4 -> '24s', 125 -> '2m 05s', 11520 -> '3h 12m'."""
    value = max(0, int(round(value)))
    if value >= 3600:
        return f'{value // 3600}h {value % 3600 // 60:02d}m'
    return f'{value}s' if value < 60 else f'{value // 60}m {value % 60:02d}s'


def receipt_text(rounds, seconds) -> str:
    """The line under a finished turn: '24s · 3 rounds · 18.2k tokens · 88% cached' (what is known)."""
    parts = [duration(seconds), f"{len(rounds)} round{'s' if len(rounds) != 1 else ''}"]
    counts = [_count(r.get(name)) for r in rounds for name in ('prompt_tokens', 'generated_tokens')]
    known = [c for c in counts if c is not None]
    if known:
        parts.append(short(sum(known)) + ' tokens')
    share = cached_share(rounds[-1]) if rounds else None
    if share is not None:
        parts.append(f'{share}% cached')
    return ' · '.join(parts)


def re_read(item: dict):
    """Prompt tokens the server had to read (all of them when it did not say what it reused)."""
    prompt, cached = item.get('prompt_tokens'), item.get('cached_tokens')
    if not isinstance(prompt, int):
        return None
    return max(0, prompt - cached) if isinstance(cached, int) else prompt


def _total(rounds, name):
    values = [r[name] for r in rounds if isinstance(r.get(name), (int, float))]
    return sum(values) if values else None


def _rounds_label(rounds) -> str:
    return f"{len(rounds)} round{'s' if len(rounds) != 1 else ''}"


def side_lines(rounds) -> list:
    """The side panel's 'cost' section for one turn's rounds."""
    if not rounds:
        return [NONE]
    lines = [f"{_rounds_label(rounds)} · {seconds(_total(rounds, 'total_seconds'), 's')}",
             f"prefill {seconds(_total(rounds, 'prefill_seconds'), 's')} · "
             f"decode {seconds(_total(rounds, 'decode_seconds'), 's')}"]
    missed = next((r for r in reversed(rounds) if r.get('cache_miss')), None)
    if missed is not None:
        lines.append(f"re-read {short(re_read(missed))}: {missed['cache_miss']}")
    return lines


def table(rounds) -> str:
    """``/cost``: one row per round, then the totals."""
    if not rounds:
        return 'No model rounds yet in this conversation.'
    rows = [COLUMNS] + [(str(r['turn']), str(r['round']), short(r.get('prompt_tokens')),
                         short(r.get('cached_tokens')), short(r.get('generated_tokens')),
                         seconds(r.get('prefill_seconds')), seconds(r.get('decode_seconds')),
                         seconds(r.get('total_seconds')), r.get('cache_miss') or NONE)
                        for r in rounds]
    widths = [max(len(row[i]) for row in rows) for i in range(len(COLUMNS) - 1)]
    lines = ['  '.join(cell.ljust(width) for cell, width in zip(row, widths)) + '  ' + row[-1] for row in rows]
    lines.append(f"{_rounds_label(rounds)} · prefill {seconds(_total(rounds, 'prefill_seconds'), 's')} · "
                 f"decode {seconds(_total(rounds, 'decode_seconds'), 's')} · "
                 f"{seconds(_total(rounds, 'total_seconds'), 's')} total")
    return '\n'.join(lines)
