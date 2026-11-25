"""Trusted-project level: irreversible or out-of-scope calls still ask."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import permissions
from tools.registry import APP_ROOT


class TrustedProjectGapTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = folder.name
        (Path(self.ws) / 'sub').mkdir()
        (Path(self.ws) / 'note.txt').write_text('x')

    def decide(self, name, args):
        return permissions.decide(name, args, self.ws, permissions.TRUSTED_PROJECT)

    def test_folder_and_recursive_deletes_ask_but_a_file_delete_does_not(self):
        self.assertEqual(self.decide('file_ops', {'action': 'delete', 'path': self.ws, 'recursive': True}),
                         permissions.CONFIRM)
        self.assertEqual(self.decide('file_ops', {'action': 'delete', 'path': str(Path(self.ws) / 'sub')}),
                         permissions.CONFIRM)
        self.assertEqual(self.decide('file_ops', {'action': 'delete', 'path': str(Path(self.ws) / 'note.txt')}),
                         permissions.ALLOW)

    def test_session_writes_follow_the_folder_the_session_started_in(self):
        with patch('tools.process_session.origin', return_value={'tool': 'run_command', 'args': {'cwd': 'C:\\'}}):
            self.assertEqual(self.decide('process_session', {'session_id': 's', 'action': 'write', 'input': 'x'}),
                             permissions.CONFIRM)
        with patch('tools.process_session.origin', return_value={'tool': 'run_command', 'args': {'cwd': self.ws}}):
            self.assertEqual(self.decide('process_session', {'session_id': 's', 'action': 'write', 'input': 'x'}),
                             permissions.ALLOW)
        with patch('tools.process_session.origin', return_value=None):
            self.assertEqual(self.decide('process_session', {'session_id': 's', 'action': 'write', 'input': 'x'}),
                             permissions.CONFIRM)

    def test_commands_in_verna_source_ask_even_when_it_is_the_project(self):
        decision = permissions.decide('run_command', {'argv': ['git', 'status'], 'cwd': str(APP_ROOT)},
                                      str(APP_ROOT), permissions.TRUSTED_PROJECT)
        self.assertEqual(decision, permissions.CONFIRM)


if __name__ == '__main__':
    unittest.main()
