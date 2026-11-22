import io
import os
import tempfile
import unittest

from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.keys import Keys
from prompt_toolkit.key_binding.key_processor import KeyPress
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from App.cli import approvals, commands, keys
from App.cli.render import Renderer


class ShiftEnterTests(unittest.TestCase):
    def test_shift_enter_maps_to_newline(self):
        from prompt_toolkit.input import win32
        from prompt_toolkit.win32_types import KEY_EVENT_RECORD
        self.assertTrue(keys.install_shift_enter())
        reader = win32.ConsoleInputReader.__new__(win32.ConsoleInputReader)

        def record(shift):
            ev = KEY_EVENT_RECORD()
            ev.KeyDown = True
            ev.VirtualKeyCode = 0x0D
            ev.uChar.UnicodeChar = '\r'
            ev.ControlKeyState = 0x0010 if shift else 0
            return ev

        self.assertEqual(reader._event_to_key_presses(record(True)), [KeyPress(Keys.ControlJ, '\n')])
        plain = reader._event_to_key_presses(record(False))
        self.assertEqual([k.key for k in plain], [Keys.ControlM])


class MentionAndShellTests(unittest.TestCase):
    def test_parse_mentions_file_vs_name(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, 'src'))
            path = os.path.join(d, 'src', 'app.py')
            with open(path, 'w') as f:
                f.write('x')
            text, files = commands.parse_mentions('look at @src/app.py and @review-code and @missing.txt', d)
            self.assertEqual(files, [os.path.abspath(path)])
            self.assertNotIn('app.py', text)
            self.assertIn('@review-code', text)
            self.assertIn('@missing.txt', text)

    def test_run_shell_captures_output_in_folder(self):
        with tempfile.TemporaryDirectory() as d:
            res = commands.run_shell('cd', d)
            self.assertEqual(res.code, 0)
            self.assertEqual(os.path.normcase(os.path.realpath(res.output.strip())),
                             os.path.normcase(os.path.realpath(d)))
            self.assertEqual(commands.run_shell('exit 3', d).code, 3)


class ConfirmTests(unittest.TestCase):
    def _ask(self, data):
        event = {'id': '1', 'name': 'run_command', 'args': {'command': 'dir'},
                 'conversation_id': 'c', 'task_id': 't'}
        with create_pipe_input() as inp:
            inp.send_text(data)
            return approvals.ask_confirm(event, input=inp, output=DummyOutput())

    def test_confirm_keys_map_to_answers(self):
        self.assertEqual(self._ask('y'), 'yes')
        self.assertEqual(self._ask('a'), 'conversation')
        self.assertEqual(self._ask('n'), 'no')
        self.assertEqual(self._ask('\x1b'), 'no')


class RendererTests(unittest.TestCase):
    def test_renderer_collapses_thinking_and_formats_tools(self):
        console = Console(record=True, width=100, file=io.StringIO())
        r = Renderer(console)
        r.thought('hmm')
        r.text_delta('Hello')
        r.tool_start('file_ops', 'write a.txt')
        r.tool_result('file_ops', 'write a.txt', 'ok', 1.2)
        out = console.export_text()
        self.assertIn('thought for', out)
        self.assertIn('Hello', out)
        self.assertIn('✓ file_ops', out)

    def test_status_line_contents(self):
        r = Renderer(Console(file=io.StringIO()))
        line = r.status_line({'model': 'm', 'effort': 'high', 'permission': 'ask',
                              'ctx_used': 10, 'ctx_max': 100, 'rate': 12.5, 'queue': 0})
        for part in ('m', 'high', 'ask', '10/100', '12.5', ' · '):
            self.assertIn(part, line)
        self.assertNotIn('\n', line)
        self.assertIn('—', r.status_line({}))


if __name__ == '__main__':
    unittest.main()
