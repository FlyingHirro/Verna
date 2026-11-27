"""Fix-and-rerun is the core coding loop: a failed command may run again after a file changes.

Two identical failed commands still block a third blind replay, but once a
file mutation succeeds in between, the same test command is a new attempt
against changed code, not a replay. Declined calls stay blocked regardless.
"""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from App.verna_core import VernaCore
from tools import tool_result


class RetestAfterEditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        (self.root / 'app.py').write_text('x = 1\n', encoding='utf-8')
        self.core = VernaCore(None, persistir=False, confirm=lambda name, args: True)
        self.core._project_folder = str(self.root)
        self.command_runs = 0
        self.answer = 'yes'

    def fake_dispatch(self, name, args):
        if name == 'run_command':
            self.command_runs += 1
            return tool_result.dumps({'exit_code': 1, 'stdout': 'FAILED (failures=1)'}, 'error')
        from tools.registry import dispatch
        return dispatch(name, args)

    def run_tests_command(self):
        self.core._executar_chamadas([('run_command', {'argv': ['python', '-m', 'unittest']})])
        return tool_result.normalize(self.core.historico[-1]['content'])

    def edit(self, old, new):
        self.core._executar_chamadas([('file_ops', {'action': 'edit', 'path': str(self.root / 'app.py'),
                                                    'find': old, 'replacement': new})])
        return tool_result.normalize(self.core.historico[-1]['content'])

    def test_blind_third_replay_is_still_blocked(self):
        with patch('App.verna_core.dispatch', side_effect=self.fake_dispatch):
            self.run_tests_command()
            self.run_tests_command()
            third = self.run_tests_command()
        self.assertEqual(third['status'], 'blocked')
        self.assertEqual(self.command_runs, 2)

    def test_command_runs_again_after_a_successful_edit(self):
        with patch('App.verna_core.dispatch', side_effect=self.fake_dispatch):
            self.run_tests_command()
            self.run_tests_command()
            self.assertTrue(self.edit('x = 1', 'x = 2')['ok'])
            again = self.run_tests_command()
        self.assertNotEqual(again['status'], 'blocked')
        self.assertEqual(self.command_runs, 3)

    def test_declined_command_stays_blocked_after_an_edit(self):
        from tools import permissions
        core = VernaCore(None, persistir=False, confirm=lambda name, args: name != 'run_command',
                         permission_level=permissions.ASK)
        core._project_folder = str(self.root)
        self.core = core
        with patch('App.verna_core.dispatch', side_effect=self.fake_dispatch):
            self.run_tests_command()
            self.edit('x = 1', 'x = 2')
            again = self.run_tests_command()
        self.assertEqual(again['status'], 'blocked')
        self.assertEqual(self.command_runs, 0)


from tests.inference_isolation import isolate_module
isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
