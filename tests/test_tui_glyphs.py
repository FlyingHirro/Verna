"""Glyph table of the full-screen app and its ASCII fallback."""
import unittest


class GlyphTests(unittest.TestCase):
    def tearDown(self):
        from App.tui import glyphs
        glyphs.use_ascii(False)

    def test_unicode_by_default(self):
        from App.tui import glyphs
        self.assertEqual(glyphs.g('mark'), '◆')
        self.assertEqual(glyphs.g('spinner'), '◐◓◑◒')

    def test_ascii_swaps_every_name(self):
        from App.tui import glyphs
        glyphs.use_ascii(True)
        self.assertEqual(glyphs.g('auto'), '>>')
        self.assertEqual(glyphs.g('spinner'), '|/-\\')
        self.assertEqual(set(glyphs.UNICODE), set(glyphs.ASCII))
        self.assertTrue(all(ch.isascii() for value in glyphs.ASCII.values() for ch in value))

    def test_ascii_wanted(self):
        from App.tui import glyphs
        self.assertTrue(glyphs.ascii_wanted({'VERNA_ASCII': '1'}, 'linux'))
        self.assertFalse(glyphs.ascii_wanted({'WT_SESSION': 'x'}, 'win32'))
        self.assertFalse(glyphs.ascii_wanted({'TERM_PROGRAM': 'vscode'}, 'win32'))
        self.assertTrue(glyphs.ascii_wanted({}, 'win32'))
        self.assertFalse(glyphs.ascii_wanted({}, 'linux'))

    def test_ascii_flag_parses(self):
        from App.cli.args import parse
        self.assertTrue(parse(['--ascii']).ascii)
        self.assertFalse(parse([]).ascii)


if __name__ == '__main__':
    unittest.main()
