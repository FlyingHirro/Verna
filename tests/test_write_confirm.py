"""Found by the final eval: never make the model decode a big write twice, and reading a folder lists it.

On semver_from_spec the fixture had stub files; the model wrote 11k and 20k characters, both
writes were refused ("exists; use overwrite=true") and it generated them again: about eight
minutes of decoding thrown away at ~20 tok/s.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import action_log, tool_result


class Folder(unittest.TestCase):
    def test_reading_a_folder_lists_it_instead_of_permission_denied(self):
        from tools import file_ops
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'a.py').write_text('x')
            result = tool_result.normalize(file_ops.run({'action': 'read', 'path': folder}))
        self.assertTrue(result['ok'], result['error'])
        self.assertIn('folder', result['data']['note'])
        self.assertIn('a.py', str(result['data']))


class ConfirmWithoutResending(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)
        self.stub = self.project / 'semver.py'
        self.stub.write_text('# TODO\n', encoding='utf-8')
        audit = tempfile.TemporaryDirectory()
        self.addCleanup(audit.cleanup)
        patcher = patch.object(action_log, 'DB_PATH', Path(audit.name) / 'a.sqlite3')
        patcher.start()
        self.addCleanup(patcher.stop)
        from App.verna_core import VernaCore
        self.core = VernaCore(None, persistir=False, confirm=lambda n, a: True)
        self.core._project_folder = str(self.project)

    def call(self, args):
        self.core._runtime_harness.run_turn(self.core, lambda core: core._executar_chamadas([('file_ops', args)]))
        return tool_result.normalize(self.core.historico[-1]['content'])

    def test_an_unread_overwrite_is_refused_with_the_current_content_shown(self):
        result = self.call({'action': 'write', 'path': 'semver.py', 'text': 'def parse(v):\n    return v\n'})
        self.assertEqual(result['status'], 'conflict')
        self.assertIn('no need to resend', result['error']['message'])
        self.assertIn('# TODO', str(result['data']))
        self.assertEqual(self.stub.read_text(encoding='utf-8'), '# TODO\n')

    def test_overwrite_true_without_text_uses_the_refused_content(self):
        big = 'def parse(v):\n    return v\n' * 50
        self.call({'action': 'write', 'path': 'semver.py', 'text': big})
        result = self.call({'action': 'write', 'path': 'semver.py', 'overwrite': True})
        self.assertTrue(result['ok'], result['error'])
        self.assertEqual(self.stub.read_text(encoding='utf-8').replace('\r\n', '\n'), big)

    def test_the_kept_content_is_dropped_if_the_file_changed_meanwhile(self):
        self.call({'action': 'write', 'path': 'semver.py', 'text': 'new\n'})
        self.stub.write_text('# someone else edited\n', encoding='utf-8')
        result = self.call({'action': 'write', 'path': 'semver.py', 'overwrite': True})
        self.assertFalse(result['ok'])
        self.assertEqual(self.stub.read_text(encoding='utf-8'), '# someone else edited\n')

    def test_sending_the_refused_write_again_is_still_refused(self):
        # Only an uncertain write (timeout/cancel, or one that touched the file) may be retried
        # over the file; a refusal is not a reason to let the next attempt through.
        self.call({'action': 'write', 'path': 'semver.py', 'text': 'v = 1\n'})
        result = self.call({'action': 'write', 'path': 'semver.py', 'text': 'v = 1\n'})
        self.assertEqual(result['status'], 'conflict')
        self.assertEqual(self.stub.read_text(encoding='utf-8'), '# TODO\n')

    def test_an_explicit_overwrite_with_text_still_works_directly(self):
        result = self.call({'action': 'write', 'path': 'semver.py', 'text': 'v = 1\n', 'overwrite': True})
        self.assertTrue(result['ok'], result['error'])


from tests.inference_isolation import isolate_module  # noqa: E402
isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
