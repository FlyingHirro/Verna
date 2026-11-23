"""The creation skill persists tools across a real child-process boundary."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from App.verna_core import VernaCore
from tools import generated_tool_support as support, registry, skills, tool_result

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'skills/create-tool/scripts/manage_tool.py'

def setUpModule():
    # Tests that build a core without a fixed level must not inherit the user's saved level.
    from tools import permissions
    unittest.enterModuleContext(permissions.pinned('ask'))


class CreateToolSkillTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.generated = self.root / 'generated'
        self.generated.mkdir()
        for attribute, value in (
            ('TOOLS', list(registry.TOOLS)), ('_DISPATCH', dict(registry._DISPATCH)),
            ('_TOOLS_REQUEREM_CONFIRMACAO', set(registry._TOOLS_REQUEREM_CONFIRMACAO)),
            ('_GENERATED_SOURCES', {}), ('GENERATED_DIR', str(self.generated)),
        ):
            change = patch.object(registry, attribute, value)
            change.start()
            self.addCleanup(change.stop)
        # The core holds a reference to TOOLS, so bind its isolated list too.
        change = patch('App.verna_core.TOOLS', registry.TOOLS)
        change.start()
        self.addCleanup(change.stop)
        self.spec = self.root / 'spec.json'
        self.target = self.generated / 'skill_fixture.py'

    def install(self, core, yield_time_ms=None, **fields):
        self.spec.write_text(json.dumps(fields), encoding='utf-8')
        # Patch only the child process's installation root. Execute the actual
        # skill entry point and real installer, never a fake subprocess result.
        code = (
            'import runpy, sys\n'
            'from tools import registry, generated_tool_support as support\n'
            f'registry.GENERATED_DIR = support.PASTA_GERADAS = {str(self.generated)!r}\n'
            'registry._GENERATED_SOURCES.clear()\n'
            'registry.refresh_generated_tools()\n'
            f'sys.argv = [{str(SCRIPT)!r}, {str(self.spec)!r}]\n'
            f'runpy.run_path({str(SCRIPT)!r}, run_name="__main__")\n'
        )
        return tool_result.normalize(core._executar_uma_chamada('execute_code', {
            'language': 'python', 'code': code, 'cwd': str(ROOT), 'timeout': 30,
            'resources': {'read': [str(self.spec)], 'write': [str(self.target)]},
            **({'yield_time_ms': yield_time_ms} if yield_time_ms is not None else {}),
        }))

    @staticmethod
    def new_spec(**extra):
        return {'acao': 'criar', 'name': 'skill_fixture', 'tool_description': 'Fixture greeting',
                'parameters': {'type': 'object', 'properties': {'name': {'type': 'string'}},
                               'required': ['name']},
                'implementation': "return 'Hello ' + args['name']", **extra}

    def test_skill_is_discoverable_and_retired_tool_cannot_execute(self):
        item = skills.read('create-tool')
        self.assertEqual(item['directory'], str(SCRIPT.parents[1]))
        self.assertIn('manage_tool.py', item['content'])
        self.assertNotIn('create_tool', registry._DISPATCH)
        self.assertFalse(any(t['function']['name'] == 'create_tool' for t in registry.TOOLS))
        self.assertIn('create-tool', tool_result.text(registry.dispatch('create_tool', {})))
        core = VernaCore(None, persistir=False)
        self.assertIsNone(core._extrair_tool_call_manual(json.dumps(self.new_spec())))
        core._preparar_toolkit('@create-tool create a greeting tool')
        self.assertIn('create-tool', core._active_skills)

    def test_real_script_create_update_and_execution_keep_approval(self):
        confirm = Mock(return_value=True)
        core = VernaCore(None, persistir=False, confirm=confirm)
        result = self.install(core, **self.new_spec())
        self.assertTrue(result['ok'], result)
        self.assertIn('skill_fixture', result['data']['generated_tools']['loaded'])
        self.assertTrue(self.target.is_file())
        self.assertTrue(registry.requer_confirmacao('skill_fixture', {'name': 'Hiro'}))
        loaded = tool_result.payload(core._executar_uma_chamada('load_tools', {'names': ['skill_fixture']}))
        self.assertIn('skill_fixture', loaded['loaded'])
        self.assertEqual(tool_result.payload(core._executar_uma_chamada('skill_fixture', {'name': 'Hiro'})), 'Hello Hiro')
        confirm.assert_called_with('skill_fixture', {'name': 'Hiro'})
        updated = self.install(core, acao='atualizar', name='skill_fixture', implementation="return 'Updated ' + args['name']")
        self.assertTrue(updated['ok'], updated)
        self.assertEqual(tool_result.payload(core._executar_uma_chamada('skill_fixture', {'name': 'Hiro'})), 'Updated Hiro')
        confirm.return_value = False
        declined = tool_result.normalize(core._executar_uma_chamada('skill_fixture', {'name': 'Hiro'}))
        self.assertEqual(declined['status'], 'declined')
        self.target.unlink()
        self.assertEqual(registry.refresh_generated_tools()['removed'], ['skill_fixture'])
        self.assertNotIn('skill_fixture', registry._DISPATCH)

    def test_declined_script_does_not_create_tool(self):
        core = VernaCore(None, persistir=False, confirm=lambda *_: False)
        self.assertEqual(self.install(core, **self.new_spec())['status'], 'declined')
        self.assertFalse(self.target.exists())
        self.assertNotIn('skill_fixture', registry._DISPATCH)

    def test_yielded_script_reloads_after_session_poll(self):
        core = VernaCore(None, persistir=False, confirm=lambda *_: True)
        result = self.install(core, yield_time_ms=0, **self.new_spec())
        self.assertTrue(result['ok'], result)
        identity = result['data']['session_id']
        loaded = result['data'].get('generated_tools', {}).get('loaded', [])
        for _ in range(5):
            if not result['data']['running']:
                break
            result = tool_result.normalize(core._executar_uma_chamada('process_session', {
                'session_id': identity, 'action': 'poll', 'yield_time_ms': 5000}))
            self.assertTrue(result['ok'], result)
            loaded += result['data'].get('generated_tools', {}).get('loaded', [])
        self.assertFalse(result['data']['running'])
        self.assertEqual(result['data']['exit_code'], 0)
        self.assertIn('skill_fixture', loaded)
        self.assertEqual(tool_result.payload(registry.dispatch('skill_fixture', {'name': 'Hiro'})), 'Hello Hiro')

    def test_validator_failure_preserves_working_tool_and_schema(self):
        core = VernaCore(None, persistir=False, confirm=lambda *_: True)
        self.assertTrue(self.install(core, **self.new_spec())['ok'])
        before = self.target.read_bytes()
        for implementation in ('', '...', 'if True:\n    return "incomplete"'):
            with self.subTest(implementation=implementation):
                result = self.install(core, acao='atualizar', name='skill_fixture', implementation=implementation)
                # Empty updates preserve saved implementation by design.
                if implementation:
                    self.assertFalse(result['ok'], result)
                self.assertEqual(self.target.read_bytes(), before)
        self.assertEqual(tool_result.payload(registry.dispatch('skill_fixture', {'name': 'Hiro'})), 'Hello Hiro')

    def test_failed_import_rolls_back_persisted_update(self):
        core = VernaCore(None, persistir=False, confirm=lambda *_: True)
        self.assertTrue(self.install(core, **self.new_spec())['ok'])
        before = self.target.read_bytes()
        result = self.install(core, acao='atualizar', name='skill_fixture', implementation=
            'import verna_nonexistent_skill_test_dependency\ndef run(args):\n    return "broken"')
        self.assertFalse(result['ok'], result)
        self.assertEqual(self.target.read_bytes(), before)
        self.assertEqual(tool_result.payload(registry.dispatch('skill_fixture', {'name': 'Hiro'})), 'Hello Hiro')

    def test_refresh_failure_preserves_live_tool_and_cannot_replace_builtin(self):
        core = VernaCore(None, persistir=False, confirm=lambda *_: True)
        self.assertTrue(self.install(core, **self.new_spec())['ok'])
        self.target.write_text('invalid python !', encoding='utf-8')
        self.assertTrue(registry.refresh_generated_tools()['errors'])
        self.assertEqual(tool_result.payload(registry.dispatch('skill_fixture', {'name': 'Hiro'})), 'Hello Hiro')
        original = registry._DISPATCH['file_ops']
        (self.generated / 'collision.py').write_text(
            support._montar_modulo('file_ops', 'collision', {}, '', 'return "wrong"'), encoding='utf-8')
        self.assertTrue(registry.refresh_generated_tools()['errors'])
        self.assertIs(registry._DISPATCH['file_ops'], original)

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
