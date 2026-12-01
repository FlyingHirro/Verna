"""Two leftovers from re-measuring cross_module_refactor (2026-12-01).

1. With another project active, the model read Verna's own folder first and then invented a
   path mixing Verna's location with the project's (C:/Users/.../Desktop/Temp/hx-...). The
   system prompt listed Verna's tools and application folders before the working directory.
2. The model wrote five files in five rounds even after a hint. Reads stopped doing that once
   one call could carry several files (paths=[...]); changes get the same: files=[...].
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import action_log, tool_result

APP_ROOT = str(Path(__file__).resolve().parents[1])


def answer(text='Done'):
    return {'message': {'role': 'assistant', 'content': text}}


class Core(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name).resolve()
        audit = tempfile.TemporaryDirectory()
        self.addCleanup(audit.cleanup)
        patcher = patch.object(action_log, 'DB_PATH', Path(audit.name) / 'a.sqlite3')
        patcher.start()
        self.addCleanup(patcher.stop)
        from App.verna_core import VernaCore
        self.core = VernaCore(None, persistir=False, confirm=lambda n, a: True)

    def system_prompt_after_a_turn(self):
        with patch.object(self.core, '_consultar_com_recuperacao', return_value=answer()):
            self.core.enviar_mensagem('hi')
        return self.core.historico[0]['content']


class OtherProjectsDoNotSeeVernasFolders(Core):
    def test_an_outside_project_hides_vernas_own_folders(self):
        self.core._project_folder = str(self.project)
        prompt = self.system_prompt_after_a_turn()
        self.assertNotIn('APPLICATION DIRECTORY', prompt)
        self.assertNotIn(APP_ROOT, prompt.split('[End operating instructions]')[-1])

    def test_without_a_project_vernas_folders_stay(self):
        self.assertIn('APPLICATION DIRECTORY', self.system_prompt_after_a_turn())

    def test_verna_itself_as_the_project_keeps_them(self):
        self.core._project_folder = APP_ROOT
        self.assertIn('APPLICATION DIRECTORY', self.system_prompt_after_a_turn())


class SeveralFilesInOneCall(Core):
    def setUp(self):
        super().setUp()
        self.core._project_folder = str(self.project)
        (self.project / 'a.py').write_text('a = 1\n', encoding='utf-8')

    def run_calls(self, calls):
        self.core._runtime_harness.run_turn(self.core, lambda core: core._executar_chamadas(calls))
        return [tool_result.normalize(m['content']) for m in self.core.historico if m.get('role') == 'tool']

    def test_writes_and_edits_to_several_files_are_one_call_and_one_result(self):
        results = self.run_calls([('file_ops', {'action': 'write', 'path': '.', 'files': [
            {'path': 'new.py', 'text': 'n = 1\n'},
            {'path': 'a.py', 'find': 'a = 1', 'replacement': 'a = 2'}]})])
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]['ok'], results[0]['error'])
        self.assertEqual([f['path'] for f in results[0]['data']['files']], ['new.py', 'a.py'])
        self.assertEqual((self.project / 'new.py').read_text(encoding='utf-8'), 'n = 1\n')
        self.assertEqual((self.project / 'a.py').read_text(encoding='utf-8'), 'a = 2\n')

    def test_one_failing_file_fails_the_call_and_names_it(self):
        results = self.run_calls([('file_ops', {'action': 'edit', 'path': '.', 'files': [
            {'path': 'a.py', 'find': 'missing text', 'replacement': 'x'},
            {'path': 'b.py', 'text': 'b = 1\n'}]})])
        self.assertFalse(results[0]['ok'])
        self.assertIn('a.py', results[0]['error']['message'])
        statuses = {f['path']: f['ok'] for f in results[0]['data']['files']}
        self.assertEqual(statuses, {'a.py': False, 'b.py': True})

    def test_each_file_goes_through_the_normal_checks(self):
        # An unread existing file is still refused (its content kept), exactly as a single write.
        results = self.run_calls([('file_ops', {'action': 'write', 'path': '.', 'files': [
            {'path': 'a.py', 'text': 'a = 3\n'}]})])
        self.assertFalse(results[0]['ok'])
        self.assertEqual(results[0]['data']['files'][0]['status'], 'conflict')
        self.assertEqual((self.project / 'a.py').read_text(encoding='utf-8'), 'a = 1\n')

    def test_the_schema_offers_files(self):
        from tools import file_ops
        self.assertIn('files', file_ops.SCHEMA['function']['parameters']['properties'])


from tests.inference_isolation import isolate_module  # noqa: E402
isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
