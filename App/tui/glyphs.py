"""Every glyph the full-screen app draws, with an ASCII stand-in for consoles that lack them.

Widgets call ``g(name)`` instead of writing a symbol, so ``use_ascii(True)`` (``verna --ascii``,
or ``ascii_wanted`` at startup) swaps all of them at once.
"""
UNICODE = {
    'mark': '◆', 'you': '›', 'chat': '›', 'auto': '»', 'plan': '◇', 'thought': '∴',
    'closed': '▸', 'open': '▾', 'branch': '├', 'pipe': '│', 'last': '└',
    'done': '●', 'pending': '○', 'meter_on': '▰', 'meter_off': '▱', 'fail': '✗', 'ok': '✓',
    'tl': '╭', 'tr': '╮', 'bl': '╰', 'br': '╯', 'h': '─', 'v': '│', 'spinner': '◐◓◑◒',
}
ASCII = {
    'mark': '*', 'you': '>', 'chat': '>', 'auto': '>>', 'plan': '?', 'thought': '~',
    'closed': '+', 'open': '-', 'branch': '|', 'pipe': '|', 'last': '|',
    'done': '*', 'pending': '.', 'meter_on': '#', 'meter_off': '.', 'fail': 'x', 'ok': 'v',
    'tl': '+', 'tr': '+', 'bl': '+', 'br': '+', 'h': '-', 'v': '|', 'spinner': '|/-\\',
}
_table = UNICODE


def g(name: str) -> str:
    """The glyph called ``name`` in the current table (Unicode unless ``use_ascii(True)``)."""
    return _table[name]


def use_ascii(on: bool) -> None:
    global _table
    _table = ASCII if on else UNICODE


def ascii_wanted(env, platform: str) -> bool:
    """True when the console probably cannot draw the Unicode glyphs: ``VERNA_ASCII=1``, or a
    Windows console that is neither Windows Terminal (``WT_SESSION``) nor another modern
    terminal that names itself (``TERM_PROGRAM``, e.g. VS Code)."""
    if env.get('VERNA_ASCII') == '1':
        return True
    if platform == 'win32':
        return not (env.get('WT_SESSION') or env.get('TERM_PROGRAM'))
    return False
