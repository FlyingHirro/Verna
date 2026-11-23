"""The VERNA wordmark: a hand-made pixel-block font (two-column strokes, half-block curves).

``logo_lines`` gives the big logo when the terminal has room and a one-line wordmark
otherwise. ``SPLIT`` / ``COMPACT_SPLIT`` mark where "VER" ends, so the home screen can draw
VER in a dim tone and NA in the brand colour.
"""

# Each glyph is 8 columns x 5 rows; every row of a glyph has the same width.
_GLYPHS = {
    'V': ('██    ██',
          '██    ██',
          '▀██  ██▀',
          ' ▀████▀ ',
          '  ▀██▀  '),
    'E': ('████████',
          '██      ',
          '██████  ',
          '██      ',
          '████████'),
    'R': ('███████▄',
          '██    ██',
          '███████▀',
          '██  ▀██▄',
          '██    ██'),
    'N': ('███▄  ██',
          '██▀█▄ ██',
          '██ ▀█▄██',
          '██  ▀███',
          '██    ██'),
    'A': (' ▄████▄ ',
          '██▀  ▀██',
          '████████',
          '██    ██',
          '██    ██'),
}
_WORD = 'VERNA'
_GAP = '  '
_GLYPH_WIDTH = 8

COMPACT = 'V E R N A'
SPLIT = 3 * (_GLYPH_WIDTH + len(_GAP))  # Columns of "VER" plus its trailing gap.
COMPACT_SPLIT = COMPACT.index('N')
MIN_WIDTH = 64   # Below this many terminal columns (or MIN_HEIGHT rows) use COMPACT.
MIN_HEIGHT = 20


def _big() -> list:
    rows = len(_GLYPHS[_WORD[0]])
    return [_GAP.join(_GLYPHS[letter][row] for letter in _WORD) for row in range(rows)]


def logo_lines(width: int, height: int) -> list:
    """The logo rows for a terminal of ``width`` x ``height`` cells (all rows equal length)."""
    if width >= MIN_WIDTH and height >= MIN_HEIGHT:
        return _big()
    return [COMPACT]
