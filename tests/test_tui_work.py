"""Tool groups of the full-screen app: tool names, result facts, short paths, the folded summary."""
import json
import unittest


def fact(name, args, data, ok=True):
    from App.tui import work
    return work.result_fact(name, args, json.dumps({'result_version': 1, 'ok': ok, 'data': data}))


class WorkTests(unittest.TestCase):
    def test_summary_counts_by_tool_name_with_total_time(self):
        from App.tui import work
        steps = [('file_ops', 'ok', 0.1)] * 5 + [('run_command', 'error', 3.0), ('run_command', 'ok', 1.0)]
        self.assertEqual(work.summary_text(steps), ('7 steps · file_ops 5 · run_command 2 · 4.5s', 1, 0))
        self.assertEqual(work.summary_text([('grep', 'ok', None)]), ('1 step · grep 1', 0, 0))
        self.assertEqual(work.summary_text([('grep', 'ok', 75.0)]), ('1 step · grep 1 · 1m 15s', 0, 0))

    def test_summary_counts_stopped_steps_apart(self):
        from App.tui import work
        steps = [('run_command', 'error', 1.0), ('run_command', 'stopped', None)]
        self.assertEqual(work.summary_text(steps), ('2 steps · run_command 2 · 1.0s', 1, 1))

    def test_tool_name(self):
        from App.tui import work
        self.assertEqual(work.tool_name('run_command'), 'run_command')
        self.assertEqual(work.tool_name('mcp spotify_play'), 'spotify_play')
        self.assertEqual(work.tool_name(''), 'tool')

    def test_result_fact(self):
        from App.tui import work
        self.assertEqual(fact('file_ops', {'action': 'read'}, {'text': 'a\nb\nc\n'}), ('3 lines', ''))
        self.assertEqual(fact('file_ops', {'action': 'read'}, {'text': 'a\nb', 'truncated': True}), ('2+ lines', ''))
        self.assertEqual(fact('file_ops', {'action': 'read'}, {'files': [{}, {}, {}]}), ('3 files', ''))
        self.assertEqual(fact('file_ops', {'action': 'list'}, {'entries': ['a', 'b'], 'total': 12}), ('12 entries', ''))
        self.assertEqual(fact('file_ops', {'action': 'glob'}, {'entries': ['a', 'b']}), ('2 matches', ''))
        self.assertEqual(fact('grep', {}, {'entries': [{}], 'truncated': True}), ('1+ match', ''))
        self.assertEqual(fact('run_command', {}, {'exit_code': 0, 'running': False}), ('exit 0', ''))
        self.assertEqual(fact('run_command', {}, {'exit_code': 3, 'running': False}, ok=False), ('exit 3', 'error'))
        self.assertEqual(fact('run_command', {}, {'running': True}), ('running', ''))
        self.assertEqual(fact('run_command', {}, {'timed_out': True, 'exit_code': None}), ('timed out', 'error'))
        self.assertEqual(work.result_fact('file_ops', {}, 'not json at all'), ('', ''))
        self.assertEqual(fact('web_search', {}, {'results': []}), ('', ''))

    def test_short_path(self):
        from App.tui import work
        folder = r'C:\projects\Zephyr'
        self.assertEqual(work.short_path(r'read C:\projects\Zephyr\src\canvas.js', folder), r'read src\canvas.js')
        self.assertEqual(work.short_path(r'list c:\Projects\zephyr', folder), 'list .')
        self.assertEqual(work.short_path(r'read D:\other\x.py', folder), r'read D:\other\x.py')
        self.assertEqual(work.short_path('read C:/projects/Zephyr/src/a.js', folder), 'read src/a.js')
        self.assertEqual(work.short_path(r'read C:\projects\ZephyrOld\a.js', folder), r'read C:\projects\ZephyrOld\a.js')
        self.assertEqual(work.short_path('read a.py', ''), 'read a.py')

    def test_diff_counts(self):
        from App.tui import work
        self.assertEqual(work.diff_counts('--- a/x\n+++ b/x\n@@ -1 +1 @@\n-old\n+new\n+more\n'), (2, 1))
        self.assertEqual(work.diff_counts(''), (0, 0))

    def test_mix(self):
        from App.tui import work
        self.assertEqual(work.mix('#ffffff', '#000000', 0.5), '#808080')
        self.assertEqual(work.mix('#a8dec0', '#181b20', 0.0), '#181b20')


if __name__ == '__main__':
    unittest.main()


class StepRowTests(unittest.TestCase):
    def test_a_cut_target_never_touches_the_fact(self):
        from rich.console import Console
        from App.tui.widgets import PALETTE, ToolLine, _THEME_FALLBACKS
        line = ToolLine('file_ops', 'read src/canvas.js, dev/ipc-harness/server.py, more/and/more/files.py')
        line.fact = '3 files'
        line.state = 'ok'
        line.duration = 0.0
        import io
        console = Console(width=60, record=True, color_system=None, file=io.StringIO())
        console.print(line.content({**PALETTE, **_THEME_FALLBACKS}))
        row = console.export_text().splitlines()[0]
        self.assertIn('…  3 files', row)
