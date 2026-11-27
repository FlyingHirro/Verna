"""Edits that miss the exact text by a near-copy mistake still land, and misses explain themselves.

Small local models routinely copy a block with curly quotes, lost trailing
spaces, the wrong indentation or a pasted line-number prefix. Each fallback
tier only applies when the exact text is absent and the relaxed match is
unique (or meets expected_count); everything goes through file_ops.run on a
real file.
"""
import json
from pathlib import Path
import tempfile
import unittest

from tools import file_ops


class EditMatchingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'module.py'

    def edit(self, **args):
        return json.loads(file_ops.run(dict(action='edit', path=str(self.path), **args)))

    def write(self, text):
        self.path.write_bytes(text.encode('utf-8'))

    def text(self):
        return self.path.read_bytes().decode('utf-8')

    def test_exact_match_reports_no_relaxed_tier(self):
        self.write('a = 1\n')
        report = self.edit(find='a = 1', replacement='a = 2')
        self.assertEqual(self.text(), 'a = 2\n')
        self.assertNotIn('relaxed_matches', report)

    def test_typographic_quotes_and_dashes_match_their_ascii_forms(self):
        self.write('print("it\'s - fine")\n')
        report = self.edit(find='print(\u201cit\u2019s \u2013 fine\u201d)', replacement='print("ok")')
        self.assertEqual(self.text(), 'print("ok")\n')
        self.assertEqual(report['relaxed_matches'][0]['tier'], 'typography')
        self.assertIn('note', report)

    def test_typographic_artifacts_do_not_leak_into_ascii_code(self):
        self.write('msg = "old"\n')
        self.edit(find='msg = “old”', replacement='msg = “new”')
        self.assertEqual(self.text(), 'msg = "new"\n')

    def test_typography_already_in_the_file_is_kept_in_the_replacement(self):
        self.write('t = "“old”" \n')
        self.edit(find='t = "“old"" ', replacement='t = "“new”" ')
        self.assertEqual(self.text(), 't = "“new”" \n')

    def test_trailing_whitespace_differences_are_ignored_per_line(self):
        self.write('def f():   \n    return 1  \n\nx = 2\n')
        report = self.edit(find='def f():\n    return 1', replacement='def f():\n    return 3')
        self.assertEqual(self.text(), 'def f():\n    return 3\n\nx = 2\n')
        self.assertEqual(report['relaxed_matches'][0]['tier'], 'trailing_whitespace')

    def test_lost_indentation_matches_and_replacement_is_reindented(self):
        self.write('class A:\n    def run(self):\n        if ok:\n            go()\n        return 1\n')
        report = self.edit(find='if ok:\n    go()',
                           replacement='if ok:\n    go()\n    log()')
        self.assertEqual(self.text(), 'class A:\n    def run(self):\n        if ok:\n            go()\n'
                                      '            log()\n        return 1\n')
        self.assertEqual(report['relaxed_matches'][0]['tier'], 'indentation')

    def test_space_indented_find_lands_in_tab_indented_file_using_tabs(self):
        self.write('func main() {\n\tif x {\n\t\ty()\n\t}\n}\n')
        self.edit(find='    if x {\n        y()\n    }', replacement='    if x {\n        z()\n    }')
        self.assertEqual(self.text(), 'func main() {\n\tif x {\n\t\tz()\n\t}\n}\n')

    def test_pasted_line_number_prefixes_are_stripped(self):
        self.write('one = 1\ntwo = 2\nthree = 3\n')
        report = self.edit(find='2: two = 2\n3: three = 3', replacement='2: two = 22\n3: three = 33')
        self.assertEqual(self.text(), 'one = 1\ntwo = 22\nthree = 33\n')
        self.assertEqual(report['relaxed_matches'][0]['tier'], 'line_numbers')

    def test_relaxed_match_must_still_be_unique(self):
        self.write('def a():\n    x = 1\n\ndef b():\n        x = 1\n')
        with self.assertRaisesRegex(ValueError, 'found 2 matches.*file unchanged'):
            self.edit(find='x = 1 ', replacement='x = 2')
        self.assertEqual(self.text(), 'def a():\n    x = 1\n\ndef b():\n        x = 1\n')

    def test_exact_match_wins_over_relaxed_candidates(self):
        self.write('    value = 1\nvalue = 1\n')
        self.edit(find='value = 1\n', replacement='value = 9\n', expected_count=2)
        self.assertEqual(self.text(), '    value = 9\nvalue = 9\n')

    def test_crlf_file_keeps_crlf_through_indentation_tier(self):
        self.write('class K:\r\n    if a:\r\n        b()\r\n')
        self.edit(find='if a:\n    b()', replacement='if a:\n    c()')
        self.assertEqual(self.path.read_bytes(), b'class K:\r\n    if a:\r\n        c()\r\n')

    def test_flattened_block_is_not_guessed(self):
        self.write('if a:\n    b()\n')
        with self.assertRaisesRegex(ValueError, 'found 0 matches'):
            self.edit(find='if a:\nb()', replacement='if a:\nc()')

    def test_batch_entries_can_use_different_tiers(self):
        self.write('x = "a"\ndef f():\n    if y:\n        z()\n')
        report = self.edit(edits=[{'find': 'x = \u201ca\u201d', 'replacement': 'x = "b"'},
                                  {'find': 'if y:\n    z()', 'replacement': 'if y:\n    w()'}])
        self.assertEqual(self.text(), 'x = "b"\ndef f():\n    if y:\n        w()\n')
        self.assertEqual([m['edit'] for m in report['relaxed_matches']], [1, 2])

    def test_already_applied_edit_is_named_as_such(self):
        self.write('total = compute(items)\n')
        with self.assertRaisesRegex(ValueError, 'already'):
            self.edit(find='total = sum(items)', replacement='total = compute(items)')
        self.assertEqual(self.text(), 'total = compute(items)\n')

    def test_miss_shows_closest_numbered_lines_and_first_difference(self):
        self.write('import os\n\ndef add(a, b):\n    total = a+b\n    return total\n\nprint(add(1, 2))\n')
        with self.assertRaises(ValueError) as caught:
            self.edit(find='def add(a, b):\n    total = a + b\n    return total',
                      replacement='def add(a, b):\n    return a + b')
        message = str(caught.exception)
        self.assertIn('found 0 matches', message)
        self.assertIn('3|def add(a, b):', message)
        self.assertIn('4|    total = a+b', message)
        self.assertIn('line 4', message)
        self.assertNotIn('7|', message)
        self.assertEqual(self.text(), 'import os\n\ndef add(a, b):\n    total = a+b\n    return total\n\nprint(add(1, 2))\n')

    def test_miss_without_any_similar_text_says_so_briefly(self):
        self.write('alpha\nbeta\n')
        with self.assertRaises(ValueError) as caught:
            self.edit(find='completely unrelated content here', replacement='x')
        self.assertIn('found 0 matches', str(caught.exception))
        self.assertNotIn('|alpha', str(caught.exception))


if __name__ == '__main__':
    unittest.main()


class MixedLineEndingTests(unittest.TestCase):
    """Reads show LF; edits written with LF keep every line's real ending (CRLF, LF or mixed)."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'legacy.py'

    def edit(self, **args):
        return json.loads(file_ops.run(dict(action='edit', path=str(self.path), **args)))

    def test_multiline_edit_in_crlf_region_of_mixed_file_keeps_endings(self):
        self.path.write_bytes(b'a = 1\r\nb = 2\r\nc = 3\nd = 4\r\n')
        self.edit(find='a = 1\nb = 2\n', replacement='a = 10\nb = 20\n')
        self.assertEqual(self.path.read_bytes(), b'a = 10\r\nb = 20\r\nc = 3\nd = 4\r\n')

    def test_edit_spanning_lf_and_crlf_lines_keeps_each_ending(self):
        self.path.write_bytes(b'one\r\ntwo\nthree\r\n')
        self.edit(find='two\nthree', replacement='TWO\nTHREE')
        self.assertEqual(self.path.read_bytes(), b'one\r\nTWO\nTHREE\r\n')

    def test_added_lines_take_the_regions_ending(self):
        self.path.write_bytes(b'x\ndef f():\r\n    return 1\r\ny\n')
        self.edit(find='def f():\n    return 1\n', replacement='def f():\n    a = 1\n    return a\n')
        self.assertEqual(self.path.read_bytes(), b'x\ndef f():\r\n    a = 1\r\n    return a\r\ny\n')

    def test_relaxed_match_in_mixed_file_keeps_endings(self):
        self.path.write_bytes(b'class K:\r\n    if a:  \r\n        b()\n')
        self.edit(find='if a:\n    b()', replacement='if a:\n    c()')
        self.assertEqual(self.path.read_bytes(), b'class K:\r\n    if a:\r\n        c()\n')

    def test_cp1252_mixed_file_round_trips(self):
        original = 'título = "São"\r\nvalor = 1\ntexto = "é"\r\n'.encode('cp1252')
        self.path.write_bytes(original)
        self.edit(find='valor = 1\n', replacement='valor = 2\n', encoding='cp1252')
        self.assertEqual(self.path.read_bytes(), original.replace(b'valor = 1', b'valor = 2'))

    def test_read_reports_line_endings_only_when_not_plain_lf(self):
        self.path.write_bytes(b'a\r\nb\nc\r\n')
        page = json.loads(file_ops.run({'action': 'read', 'path': str(self.path)}))
        self.assertEqual(page['text'], 'a\nb\nc\n')
        self.assertIn('mixed', page['line_endings'])
        self.path.write_bytes(b'a\nb\n')
        self.assertNotIn('line_endings', json.loads(file_ops.run({'action': 'read', 'path': str(self.path)})))
