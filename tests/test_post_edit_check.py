"""Post-edit checkers: real pyright/node/json runs and baseline diffing."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import post_edit_check
from tools.post_edit_check import checker_for, run_check, compare

PYRIGHT = shutil.which('pyright', path=str(Path(sys.executable).parent)) or shutil.which('pyright')


class CheckerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='edit check ç ')
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)

    def write(self, name, text):
        path = self.dir / name
        path.write_text(text, encoding='utf-8')
        return path

    def test_checker_selection(self):
        self.assertEqual([checker_for(Path(n)) for n in ('a.py', 'b.mjs', 'c.json', 'd.md')],
                         ['pyright', 'node', 'json', None])

    @unittest.skipUnless(PYRIGHT, 'pyright not installed')
    def test_python_undefined_name_is_an_error_with_line(self):
        path = self.write('m.py', 'x = 1\nprint(y)\n')
        report = run_check(path, timeout=120)
        self.assertEqual(report['status'], 'ok')
        self.assertEqual([(e['line'], e['rule']) for e in report['errors']], [(2, 'reportUndefinedVariable')])

    @unittest.skipUnless(shutil.which('node'), 'node not installed')
    def test_js_syntax_error(self):
        report = run_check(self.write('a.js', 'function (\n'))
        self.assertEqual((report['status'], report['errors'][0]['rule']), ('ok', 'SyntaxError'))

    def test_json_parse_error_line(self):
        report = run_check(self.write('c.json', '{\n  "a": 1\n  "b": 2\n}\n'))
        self.assertEqual((report['status'], report['errors'][0]['line']), ('ok', 3))

    def test_missing_checker_and_timeout_never_raise(self):
        with patch('tools.post_edit_check._pyright_path', return_value=None):
            self.assertEqual(run_check(self.write('m.py', 'x=1\n'))['status'], 'unavailable')
        with patch('tools.post_edit_check._pyright_path', return_value='pyright'), \
             patch('tools.post_edit_check.subprocess.run', side_effect=subprocess.TimeoutExpired('pyright', 15)):
            self.assertEqual(run_check(self.write('m.py', 'x=1\n'))['status'], 'timeout')

    def test_compare_reports_only_new_errors_ignoring_line_shifts(self):
        old = [{'line': 3, 'rule': 'r1', 'message': 'm1'}]
        after = {'checker': 'pyright', 'status': 'ok', 'errors': [{'line': 9, 'rule': 'r1', 'message': 'm1'},
                                                                {'line': 4, 'rule': 'r2', 'message': 'm2'}]}
        self.assertEqual(compare('pyright', old, after),
                         {'checker': 'pyright', 'status': 'new_errors',
                          'new': [{'line': 4, 'rule': 'r2', 'message': 'm2'}], 'preexisting_count': 1})

    def test_fixing_errors_is_clean(self):
        after = {'checker': 'pyright', 'status': 'ok', 'errors': []}
        result = compare('pyright', [{'line': 1, 'rule': 'r', 'message': 'm'}], after)
        self.assertEqual((result['status'], result['new'], result['preexisting_count']), ('clean', [], 0))

    def test_new_errors_capped_at_ten(self):
        after = {'checker': 'json', 'status': 'ok',
                 'errors': [{'line': i, 'rule': 'r', 'message': str(i)} for i in range(15)]}
        self.assertEqual(len(compare('json', [], after)['new']), 10)

    def test_unavailable_after_check_passes_status_through(self):
        after = {'checker': 'node', 'status': 'timeout', 'errors': []}
        self.assertEqual(compare('node', [], after)['status'], 'timeout')

    def test_baseline_cache_keys_on_path_and_hash(self):
        cache = post_edit_check.BaselineCache()
        path = self.write('a.json', '{}')
        cache.put(path, 'h1', [{'line': 1, 'rule': 'r', 'message': 'm'}])
        self.assertEqual(len(cache.get(path, 'h1')), 1)
        self.assertIsNone(cache.get(path, 'h2'))


if __name__ == '__main__':
    unittest.main()
