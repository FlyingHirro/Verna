"""Real Blender lifecycle plus invalid-input checks for the integration helper."""
import json
from pathlib import Path
import tempfile
import unittest

from tools import blender_support
from App.verna_core import VernaCore
from tools import tool_result, registry

def setUpModule():
    # Tests that build a core without a fixed level must not inherit the user's saved level.
    from tools import permissions
    unittest.enterModuleContext(permissions.pinned('ask'))


class BlenderSupportTests(unittest.TestCase):
    def test_registered_tool_creates_and_exports_through_confirmed_dispatch(self):
        self.assertIn('blender_model', registry._DISPATCH)
        approvals = []
        core = VernaCore(None, persistir=False,
            confirm=lambda name, args: approvals.append((name,args.copy())) or True)
        def call(args):
            result = core._run_recorded_tool('blender_model', args,
                lambda: core._executar_uma_chamada('blender_model', args))
            return tool_result.normalize(result)
        with tempfile.TemporaryDirectory() as temp:
            blend, glb = Path(temp) / 'registered.blend', Path(temp) / 'registered.glb'
            created = call({'action':'create','blend_file':str(blend),'object_name':'Registered'})
            self.assertTrue(created['ok'], created)
            self.assertEqual(created['effects'][0]['change'], 'created')
            exported = call({'action':'export','blend_file':str(blend),'output_path':str(glb)})
            self.assertTrue(exported['ok'], exported)
            self.assertEqual(glb.read_bytes()[:4], b'glTF')
            self.assertEqual(exported['effects'][0]['change'], 'created')
            self.assertEqual([name for name,_ in approvals], ['blender_model','blender_model'])

    def test_create_modify_export_preview_with_real_blender(self):
        self.assertTrue(blender_support.DEFAULT_BLENDER.is_file(), 'Install verified portable Blender for this integration test')
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            blend, glb, png = root / 'demo.blend', root / 'demo.glb', root / 'demo.png'
            create = json.loads(blender_support.run_model({
                'action':'create','blend_file':str(blend),'primitive':'cube',
                'object_name':'VernaCube','location':[1,2,3]}))
            self.assertNotIn('error', create)
            self.assertIn('VernaCube', create['objects'])
            self.assertTrue(blend.read_bytes().startswith(b'BLENDER'))
            modify = json.loads(blender_support.run_model({
                'action':'modify','blend_file':str(blend),'object_name':'VernaCube',
                'location':[2,0,1], 'scale':[1.5,2,0.5]}))
            self.assertNotIn('error', modify)
            export = json.loads(blender_support.run_model({
                'action':'export','blend_file':str(blend),'output_path':str(glb)}))
            self.assertNotIn('error', export)
            self.assertEqual(glb.read_bytes()[:4], b'glTF')
            preview = json.loads(blender_support.run_model({
                'action':'preview','blend_file':str(blend),'output_path':str(png),
                'timeout':180}))
            self.assertNotIn('error', preview)
            self.assertEqual(png.read_bytes()[:8], b'\x89PNG\r\n\x1a\n')
            self.assertGreater(preview['artifact_bytes'], 10_000)
            self.assertIn('exists', json.loads(blender_support.run_model({
                'action':'export','blend_file':str(blend),'output_path':str(glb)}))['error'])

    def test_invalid_values_do_not_start_blender(self):
        with tempfile.TemporaryDirectory() as temp:
            blend = str(Path(temp) / 'bad.blend')
            for args in (
                {'action':'create','blend_file':blend,'primitive':'invalid'},
                {'action':'create','blend_file':blend,'location':[0,float('nan'),0]},
                {'action':'modify','blend_file':blend},
                {'action':'export','blend_file':blend},
            ):
                self.assertIn('error', json.loads(blender_support.run_model(args)))

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())
