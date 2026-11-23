import os
import tempfile
import unittest
from unittest import mock

from tools import registry
from tools.registry import requer_confirmacao

def setUpModule():
    # Tests that build a core without a fixed level must not inherit the user's saved level.
    from tools import permissions
    unittest.enterModuleContext(permissions.pinned('ask'))


class FileOpsConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = os.path.join(self.tmp.name, 'project')
        self.outside = os.path.join(self.tmp.name, 'elsewhere')
        os.makedirs(self.project)
        os.makedirs(self.outside)

    def ops(self, action, path, **extra):
        return requer_confirmacao('file_ops', {'action': action, 'path': path, **extra}, self.project)

    def test_reads_never_ask(self):
        for action in ('read', 'list', 'glob', 'grep', 'csv'):
            self.assertFalse(self.ops(action, os.path.join(self.outside, 'x.txt')), action)

    def test_writes_inside_project_run_without_dialog(self):
        for action in ('write', 'append', 'edit', 'mkdir'):
            self.assertFalse(self.ops(action, os.path.join(self.project, 'src', 'a.py')), action)
        self.assertFalse(self.ops('write', 'relative/a.py'))

    def test_writes_outside_project_ask(self):
        for action in ('write', 'append', 'edit', 'mkdir'):
            self.assertTrue(self.ops(action, os.path.join(self.outside, 'a.txt')), action)

    def test_writes_without_active_project_ask(self):
        self.assertTrue(requer_confirmacao('file_ops', {'action': 'write', 'path': os.path.join(self.project, 'a')}))

    def test_parent_traversal_out_of_project_asks(self):
        self.assertTrue(self.ops('write', os.path.join(self.project, '..', 'elsewhere', 'a.txt')))

    def test_move_checks_both_ends(self):
        inside = os.path.join(self.project, 'a.txt')
        self.assertFalse(self.ops('move', inside, destination=os.path.join(self.project, 'b.txt')))
        self.assertTrue(self.ops('move', inside, destination=os.path.join(self.outside, 'b.txt')))
        self.assertTrue(self.ops('rename', os.path.join(self.outside, 'docs'),
                                 destination=os.path.join(self.project, 'docs')))

    def test_missing_path_asks(self):
        self.assertTrue(requer_confirmacao('file_ops', {'action': 'move', 'path': os.path.join(self.project, 'a')},
                                           self.project))

    def test_delete_always_asks(self):
        self.assertTrue(self.ops('delete', os.path.join(self.project, 'a.txt')))

    def test_application_source_asks_even_as_active_project(self):
        app = registry.APP_ROOT
        for target in (os.path.join(app, 'tools', 'registry.py'), os.path.join(app, 'App', 'verna_core.py'),
                       os.path.join(app, 'VERNA.md'), os.path.join(app, 'skills', 'x', 'SKILL.md')):
            self.assertTrue(requer_confirmacao('file_ops', {'action': 'edit', 'path': target}, app), target)

    def test_application_scratch_output_does_not_ask(self):
        app = registry.APP_ROOT
        self.assertFalse(requer_confirmacao('file_ops', {'action': 'write', 'path': os.path.join(app, 'output', 'r.md')}, app))

    @unittest.skipUnless(hasattr(os, 'symlink'), 'symlinks unavailable')
    def test_symlink_escaping_project_asks(self):
        link = os.path.join(self.project, 'link')
        try:
            os.symlink(self.outside, link, target_is_directory=True)
        except OSError:
            self.skipTest('creating symlinks needs privileges on this system')
        self.assertTrue(self.ops('write', os.path.join(link, 'a.txt')))


class SingleGateTests(unittest.TestCase):
    def test_write_file_and_open_app_are_in_the_registry_gate(self):
        for name in ('write_file', 'open_app', 'run_command', 'download_file', 'download_via_click', 'execute_code'):
            self.assertTrue(requer_confirmacao(name, {}), name)

    def test_core_has_no_second_confirmation_list(self):
        from App import verna_core
        self.assertFalse(hasattr(verna_core, 'CONFIRM_REQUIRED'))

    def test_core_gate_passes_active_project(self):
        from App.verna_core import VernaCore
        core = VernaCore(None, persistir=False, confirm=lambda n, a: False)
        with tempfile.TemporaryDirectory() as project:
            core._project_folder = project
            with mock.patch('App.verna_core.dispatch', return_value='{"ok": true}') as dispatch:
                core._executar_operacao('file_ops', {'action': 'write', 'path': os.path.join(project, 'a.txt'),
                                                     'text': 'x'}, lambda: None)
                dispatch.assert_called_once()
            with mock.patch('App.verna_core.dispatch') as dispatch:
                result = core._executar_operacao('file_ops', {'action': 'write', 'path': os.path.join(
                    os.path.dirname(project), 'outside.txt'), 'text': 'x'}, lambda: None)
                dispatch.assert_not_called()
                self.assertIn('declined', result)

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
