"""Replacing a file the model read in this conversation needs no overwrite flag.

The flag guards against clobbering a file the model never looked at. Once it
has read the file and the file is unchanged since that read, intent is clear
(OpenCode's rule), so the write proceeds. A file never read, or changed after
the read, still needs overwrite=true (and a changed one still conflicts).
"""
import json
from pathlib import Path
import tempfile
import unittest

from App.verna_core import VernaCore
from tools import tool_result


class WriteAfterReadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.path = self.root / 'notes.txt'
        self.path.write_text('old\n', encoding='utf-8')
        self.core = VernaCore(None, persistir=False)
        self.core._project_folder = str(self.root)

    def call(self, args):
        self.core._executar_chamadas([('file_ops', dict(args, path=str(self.path)))])
        return tool_result.normalize(self.core.historico[-1]['content'])

    def test_write_replaces_a_file_read_in_this_conversation(self):
        self.assertTrue(self.call({'action': 'read'})['ok'])
        outcome = self.call({'action': 'write', 'text': 'new\n'})
        self.assertTrue(outcome['ok'], outcome)
        self.assertEqual(self.path.read_text(encoding='utf-8'), 'new\n')

    def test_write_still_refuses_a_file_never_read(self):
        outcome = self.call({'action': 'write', 'text': 'new\n'})
        self.assertFalse(outcome['ok'])
        self.assertIn('overwrite', json.dumps(outcome))
        self.assertEqual(self.path.read_text(encoding='utf-8'), 'old\n')

    def test_write_refuses_a_file_changed_after_the_read(self):
        self.call({'action': 'read'})
        self.path.write_text('changed by someone else\n', encoding='utf-8')
        outcome = self.call({'action': 'write', 'text': 'new\n'})
        self.assertFalse(outcome['ok'])
        self.assertEqual(self.path.read_text(encoding='utf-8'), 'changed by someone else\n')


from tests.inference_isolation import isolate_module
isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
