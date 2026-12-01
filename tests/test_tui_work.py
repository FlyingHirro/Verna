"""Tool groups of the full-screen app: verbs, the folded summary line, diff counts."""
import unittest


class WorkTests(unittest.TestCase):
    def test_summary(self):
        from App.tui import work
        steps = [('read', 'ok')] * 3 + [('edit', 'ok')] * 2 + [('run', 'error'), ('run', 'ok')]
        self.assertEqual(work.summary_text(steps), ('7 steps · read 3 · edited 2 · ran 2', 1))
        self.assertEqual(work.summary_text([('fetch', 'ok')]), ('1 step · 1 other', 0))
        self.assertEqual(work.summary_text([('run', 'ok'), ('read', 'ok')]), ('2 steps · ran 1 · read 1', 0))

    def test_verbs(self):
        from App.tui import work
        self.assertEqual(work.tool_verb('run_command'), 'run')
        self.assertEqual(work.tool_verb('read_file'), 'read')
        self.assertEqual(work.tool_verb('file_ops'), 'edit')
        self.assertEqual(work.tool_verb('mcp spotify_play'), 'spotify')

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
