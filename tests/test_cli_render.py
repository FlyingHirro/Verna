"""One-line summaries of tool calls (App.cli.render.tool_summary), shared by the CLI and the TUI."""
import json
import unittest

from App.cli.render import tool_summary


def summary(name, **args):
    return tool_summary(name, json.dumps(args))


class ToolSummaryTests(unittest.TestCase):
    def test_action_and_path(self):
        self.assertEqual(summary('file_ops', action='read', path='src/app.py'), 'read src/app.py')

    def test_argv_is_joined_and_quotes_spaced_parts(self):
        self.assertEqual(summary('run_command', argv=['npm', 'test']), '$ npm test')
        self.assertEqual(summary('run_command', argv=['git', 'commit', '-m', 'two words']),
                         '$ git commit -m "two words"')

    def test_command_string_still_wins(self):
        self.assertEqual(summary('run_command', command='pytest -q'), '$ pytest -q')

    def test_paths_show_the_first_two_then_a_count(self):
        self.assertEqual(summary('file_ops', action='read', path='.', paths=['a.py', 'b.py']), 'read a.py, b.py')
        self.assertEqual(summary('file_ops', action='read', path='.', paths=['a.py', 'b.py', 'c.py', 'd.py']),
                         'read a.py, b.py +2')

    def test_not_json_is_one_line(self):
        self.assertEqual(tool_summary('x', 'plain\ntext'), 'plain text')


if __name__ == '__main__':
    unittest.main()
