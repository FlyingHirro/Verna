"""Source access includes native tools, independent of the active project."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from App.verna_core import VernaCore, TOOLS_DIRECTORY
from tools import action_log, tool_result, registry

def setUpModule():
    # Tests that build a core without a fixed level must not inherit the user's saved level.
    from tools import permissions
    unittest.enterModuleContext(permissions.pinned('ask'))


class ToolSourceAccessTests(unittest.TestCase):
    def test_core_knows_real_tools_directory_and_native_edit_route(self):
        core = VernaCore(None, persistir=False)
        self.assertEqual(Path(TOOLS_DIRECTORY), Path(__file__).resolve().parents[1] / 'tools')
        self.assertIn(TOOLS_DIRECTORY, core.historico[0]['content'])
        self.assertIn('Application source, App/ui, tools, skills and VERNA.md may be read and edited', core.historico[0]['content'])
        core._project_folder = str(Path(TOOLS_DIRECTORY).parent / 'another-project')
        reply = tool_result.normalize(core._executar_uma_chamada('file_ops', {
            'action':'list','path':TOOLS_DIRECTORY,'pattern':'spotify.py','limit':5}))
        self.assertTrue(reply['ok'], reply)
        self.assertIn('spotify.py', str(reply['data']))

    def test_native_read_edit_and_refused_delete_through_core(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            native = root / 'tools' / 'native.py'
            native.parent.mkdir()
            native.write_text('VALUE = 1\n', encoding='utf-8')
            approvals = []
            core = VernaCore(None, persistir=False,
                confirm=lambda name,args: approvals.append((name,args.copy())) or True)
            core._project_folder = str(root / 'other-project')
            with patch.object(action_log, 'DB_PATH', root / 'audit.db'):
                read = tool_result.normalize(core._run_recorded_tool('file_ops', {}, lambda:
                    core._executar_uma_chamada('file_ops', {'action':'read','path':str(native)})))
                self.assertTrue(read['ok'])
                self.assertEqual(approvals, [])
                edited = tool_result.normalize(core._run_recorded_tool('file_ops', {}, lambda:
                    core._executar_uma_chamada('file_ops', {'action':'edit','path':str(native),
                        'find':'VALUE = 1','replacement':'VALUE = 2'})))
                self.assertTrue(edited['ok'], edited)
                self.assertEqual(native.read_text(encoding='utf-8'), 'VALUE = 2\n')
                # The file is outside the active project, so the edit asked first.
                self.assertEqual([name for name, _ in approvals], ['file_ops'])
                core._confirm = lambda *_: False
                refused = tool_result.normalize(core._executar_uma_chamada('file_ops', {
                    'action':'delete','path':str(native)}))
                self.assertEqual(refused['status'], 'declined')
                self.assertEqual(native.read_text(encoding='utf-8'), 'VALUE = 2\n')
        description = next(t['function']['description'] for t in registry.TOOLS
                           if t['function']['name'] == 'file_ops')
        self.assertNotIn('Built-in tools cannot be modified.', description)

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())
