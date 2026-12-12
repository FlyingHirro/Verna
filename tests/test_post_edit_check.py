"""Post-edit checkers: real pyright/node/json runs and baseline diffing."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import file_ops, post_edit_check, tool_result
from tools.post_edit_check import checker_for, run_check, compare

PYRIGHT = shutil.which('pyright', path=str(Path(sys.executable).parent)) or shutil.which('pyright')


class _TempDir(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='edit check ç ')
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)

    def write(self, name, text):
        path = self.dir / name
        path.write_text(text, encoding='utf-8')
        return path


class CheckerTests(_TempDir):
    def test_checker_selection(self):
        self.assertEqual([checker_for(Path(n)) for n in ('a.py', 'b.mjs', 'c.json', 'd.md')],
                         ['python', 'node', 'json', None])

    @unittest.skipUnless(PYRIGHT, 'pyright not installed')
    def test_python_undefined_name_is_an_error_with_line(self):
        path = self.write('m.py', 'x = 1\nprint(y)\n')
        with patch.object(post_edit_check, '_ruff_path', return_value=None):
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
        with patch('tools.post_edit_check._ruff_path', return_value=None), \
             patch('tools.post_edit_check._pyright_path', return_value=None):
            self.assertEqual(run_check(self.write('m.py', 'x=1\n'))['status'], 'unavailable')
        with patch('tools.post_edit_check._ruff_path', return_value=None), \
             patch('tools.post_edit_check._pyright_path', return_value='pyright'), \
             patch('tools.post_edit_check._run', side_effect=subprocess.TimeoutExpired('pyright', 15)):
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

    def test_baseline_cache_is_safe_under_parallel_use(self):
        import threading
        cache = post_edit_check.BaselineCache(limit=4)
        path = self.write('p.json', '{}')
        failures = []

        def hammer(n):
            try:
                for i in range(400):
                    cache.put(path, f'{n}-{i % 9}', [])
                    cache.get(path, f'{n}-{i % 9}')
            except Exception as exc:
                failures.append(exc)
        threads = [threading.Thread(target=hammer, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(failures, [])
        self.assertTrue(hasattr(cache, '_lock'))

    def test_baseline_cache_keys_on_path_and_hash(self):
        cache = post_edit_check.BaselineCache()
        path = self.write('a.json', '{}')
        cache.put(path, 'h1', [{'line': 1, 'rule': 'r', 'message': 'm'}])
        self.assertEqual(len(cache.get(path, 'h1')), 1)
        self.assertIsNone(cache.get(path, 'h2'))


class TrackTests(_TempDir):
    def run_tracked(self, args, cache):
        from tools.post_edit_check import track
        with track('file_ops', args, cache) as attach:
            return attach(file_ops.run(args))

    @unittest.skipUnless(post_edit_check._ruff_path(), 'ruff not installed')
    def test_edit_introducing_error_reports_only_it(self):
        path = self.write('m.py', 'import os\nprint(undefined_a)\n')
        args = {'action': 'edit', 'path': str(path), 'find': 'import os', 'replacement': 'import os\nprint(undefined_b)'}
        out = tool_result.normalize(self.run_tracked(args, post_edit_check.BaselineCache()))
        d = out['data']['diagnostics']
        self.assertEqual((d['status'], [(e['rule'], e['line']) for e in d['new']], d['preexisting_count']),
                         ('new_errors', [('F821', 2)], 1))

    def test_failed_dry_run_and_unchecked_files_are_untouched(self):
        from tools.post_edit_check import track
        md = self.write('n.md', 'a')
        cases = ({'action': 'edit', 'path': str(md), 'find': 'a', 'replacement': 'b'},
                 {'action': 'edit', 'path': str(self.write('x.json', '{}')), 'find': '{}', 'replacement': '[]',
                  'dry_run': True},
                 {'action': 'edit', 'path': str(self.write('y.json', '{}')), 'find': 'absent', 'replacement': '[]'})
        for args in cases:
            with patch('tools.post_edit_check.run_check', wraps=run_check) as checker, \
                 track('file_ops', args, post_edit_check.BaselineCache()) as attach:
                try:
                    raw = file_ops.run(args)
                except Exception as exc:  # the failed edit raises inside the core's dispatch
                    raw = tool_result.dumps(str(exc), 'error')
                self.assertEqual(attach(raw), raw)
            if args['path'].endswith('.md') or args.get('dry_run'):
                checker.assert_not_called()

    def test_checker_crash_or_timeout_keeps_edit_result(self):
        from tools.post_edit_check import track
        path = self.write('c.json', '{}')
        args = {'action': 'write', 'path': str(path), 'text': '{"a": 1}', 'overwrite': True}
        with patch('tools.post_edit_check.run_check', return_value={'checker': 'json', 'status': 'timeout', 'errors': []}):
            out = tool_result.normalize(self.run_tracked(args, post_edit_check.BaselineCache()))
        self.assertEqual((out['status'], out['data']['diagnostics']['status']), ('ok', 'timeout'))
        with patch('tools.post_edit_check.run_check', side_effect=RuntimeError('boom')), \
             track('file_ops', args, post_edit_check.BaselineCache()) as attach:
            raw = file_ops.run(args)
            self.assertEqual(attach(raw), raw)

    def test_new_file_has_empty_baseline_and_cache_reuses_after_state(self):
        path = self.dir / 'new.json'
        cache = post_edit_check.BaselineCache()
        args = {'action': 'write', 'path': str(path), 'text': '{"a": 1', 'overwrite': True}
        first = tool_result.normalize(self.run_tracked(args, cache))
        self.assertEqual(first['data']['diagnostics']['status'], 'new_errors')
        with patch('tools.post_edit_check.run_check', wraps=run_check) as checker:
            second = tool_result.normalize(self.run_tracked({**args, 'text': '{"a": 2}'}, cache))
        self.assertEqual(checker.call_count, 1)   # baseline came from the cache
        self.assertEqual((second['data']['diagnostics']['status'],
                          second['data']['diagnostics']['preexisting_count']), ('clean', 0))

    @unittest.skipUnless(PYRIGHT, 'pyright not installed')
    def test_new_module_importing_project_package_has_no_false_errors(self):
        (self.dir / '.git').mkdir()
        (self.dir / 'pkg').mkdir()
        (self.dir / 'pkg' / '__init__.py').write_text('', encoding='utf-8')
        (self.dir / 'pkg' / 'mod.py').write_text('def f():\n    return 1\n', encoding='utf-8')
        (self.dir / 'app').mkdir()
        path = self.dir / 'app' / 'new.py'
        args = {'action': 'write', 'path': str(path), 'text': 'from pkg.mod import f\nprint(f())\n'}
        out = tool_result.normalize(self.run_tracked(args, post_edit_check.BaselineCache()))
        self.assertEqual((out['data']['diagnostics']['status'], out['data']['diagnostics']['new']), ('clean', []))

    def test_failed_baseline_never_reports_preexisting_errors_as_new(self):
        path = self.write('c.json', '{"a": 1')
        real = run_check
        calls = iter([{'checker': 'json', 'status': 'timeout', 'errors': []}])
        def flaky(target, timeout=15.0):
            return next(calls, None) or real(target, timeout)
        args = {'action': 'edit', 'path': str(path), 'find': '"a"', 'replacement': '"b"'}
        with patch('tools.post_edit_check.run_check', side_effect=flaky):
            out = tool_result.normalize(self.run_tracked(args, post_edit_check.BaselineCache()))
        self.assertEqual((out['data']['diagnostics']['status'], out['data']['diagnostics']['new']), ('unavailable', []))

    def test_write_file_keeps_legacy_text(self):
        from tools import write_file
        from tools.post_edit_check import track
        path = self.dir / 'report.json'
        args = {'path': str(path), 'conteudo': '{"ok": true}'}
        with track('write_file', args, post_edit_check.BaselineCache()) as attach:
            out = attach(write_file.run(args))
        self.assertTrue(out.startswith('Arquivo salvo em'), out)
        self.assertIn('[diagnostics]', out)
        with patch('tools.post_edit_check.run_check', wraps=run_check) as checker, \
             track('write_file', args, post_edit_check.BaselineCache()) as attach:
            refused = write_file.run(args)   # exists, no overwrite → refusal text
            self.assertEqual(attach(refused), refused)
        self.assertEqual(checker.call_count, 1)   # baseline only; no "clean" stamp on a refusal

    def test_checker_timeout_kills_the_whole_process_tree(self):
        import time
        script = ('import subprocess, sys, time; '
                  'subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"]); time.sleep(30)')
        started = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            post_edit_check._run([sys.executable, '-c', script], self.dir / 'x.py', 1.0)
        self.assertLess(time.monotonic() - started, 8)

    def test_core_dispatch_attaches_diagnostics(self):
        from App import verna_core
        self.assertIn('post_edit_check.track(', Path(verna_core.__file__).read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
