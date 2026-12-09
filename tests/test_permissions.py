import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import permissions, registry, workspace_store
from tools.permissions import ALLOW, CONFIRM, DENY, decide


class LevelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = os.path.join(self.tmp.name, 'project')
        self.outside = os.path.join(self.tmp.name, 'elsewhere')
        os.makedirs(self.project)
        os.makedirs(self.outside)
        self.app_file = os.path.join(registry.APP_ROOT, 'tools', 'registry.py')

    def d(self, level, name, args, grants=()):
        return decide(name, args, self.project, level, grants)

    def test_read_only_allows_reads_and_web_but_denies_changes(self):
        self.assertEqual(self.d('read_only', 'file_ops', {'action': 'read', 'path': self.outside}), ALLOW)
        self.assertEqual(self.d('read_only', 'web_search', {'query': 'x'}), ALLOW)
        self.assertEqual(self.d('read_only', 'fetch_page', {'url': 'https://example.com'}), ALLOW)
        for name, args in (('file_ops', {'action': 'write', 'path': os.path.join(self.project, 'a')}),
                           ('run_command', {'argv': ['dir']}), ('execute_code', {'code': 'print(1)'}),
                           ('write_file', {'path': os.path.join(self.project, 'a')}), ('browser', {'action': 'open'}),
                           ('memory', {'action': 'save'})):
            self.assertEqual(self.d('read_only', name, args), DENY, name)

    def test_ask_matches_the_registry_gate(self):
        self.assertEqual(self.d('ask', 'file_ops', {'action': 'edit', 'path': os.path.join(self.project, 'a')}), ALLOW)
        self.assertEqual(self.d('ask', 'file_ops', {'action': 'edit', 'path': os.path.join(self.outside, 'a')}), CONFIRM)
        self.assertEqual(self.d('ask', 'run_command', {'argv': ['dir'], 'cwd': self.project}), CONFIRM)

    def test_trusted_project_runs_commands_and_writes_inside_project_only(self):
        self.assertEqual(self.d('trusted_project', 'run_command', {'argv': ['dir'], 'cwd': self.project}), ALLOW)
        self.assertEqual(self.d('trusted_project', 'execute_code', {'code': '1'}), ALLOW)  # cwd defaults to project
        self.assertEqual(self.d('trusted_project', 'write_file', {'path': os.path.join(self.project, 'a.txt')}), ALLOW)
        self.assertEqual(self.d('trusted_project', 'run_command', {'argv': ['dir'], 'cwd': self.outside}), CONFIRM)
        self.assertEqual(self.d('trusted_project', 'file_ops', {'action': 'write', 'path': os.path.join(self.outside, 'a')}),
                         CONFIRM)
        self.assertEqual(self.d('trusted_project', 'download_file', {'url': 'https://example.com/x'}), CONFIRM)
        self.assertEqual(decide('run_command', {'argv': ['dir']}, None, 'trusted_project'), CONFIRM)  # no project

    def test_trusted_project_deletes_inside_project_but_asks_outside(self):
        # Commands already run freely in the project, so a delete dialog there would be theatre.
        self.assertEqual(self.d('trusted_project', 'file_ops', {'action': 'delete', 'path': os.path.join(self.project, 'a')}),
                         ALLOW)
        self.assertEqual(self.d('trusted_project', 'file_ops', {'action': 'delete', 'path': os.path.join(self.outside, 'a')}),
                         CONFIRM)

    def test_yolo_skips_dialogs(self):
        for name, args in (('run_command', {'argv': ['dir'], 'cwd': self.outside}),
                           ('file_ops', {'action': 'delete', 'path': os.path.join(self.outside, 'a')}),
                           ('download_file', {'url': 'https://example.com/x'})):
            self.assertEqual(self.d('yolo', name, args), ALLOW, name)

    def test_yolo_approves_everything_including_own_source_and_secrets(self):
        self.assertEqual(decide('file_ops', {'action': 'edit', 'path': self.app_file}, registry.APP_ROOT, 'yolo'), ALLOW)
        self.assertEqual(decide('write_file', {'path': self.app_file}, None, 'yolo'), ALLOW)
        secret = {'action': 'read', 'path': os.path.join(os.path.expanduser('~'), '.ssh', 'id_ed25519')}
        self.assertEqual(decide('file_ops', secret, None, 'yolo'), ALLOW)
        self.assertFalse(permissions.unseen_egress('fetch_page', {'url': 'https://x.example/?d=1'},
                                                   lambda _url: False, 'yolo'))

    def test_full_access_is_an_alias_for_yolo(self):
        self.assertEqual(permissions.normalize('full_access'), 'yolo')
        self.assertEqual(decide('write_file', {'path': self.app_file}, None, 'full_access'), ALLOW)

    def test_own_source_still_asks_below_yolo(self):
        for level in ('ask', 'trusted_project'):
            self.assertEqual(decide('file_ops', {'action': 'edit', 'path': self.app_file}, registry.APP_ROOT, level),
                             CONFIRM, level)
            self.assertEqual(decide('write_file', {'path': self.app_file}, None, level), CONFIRM, level)
        self.assertEqual(decide('file_ops', {'action': 'edit', 'path': self.app_file}, None, 'read_only'), DENY)

    def test_conversation_grant_skips_dialog_for_same_tool_and_action_only(self):
        grants = {permissions.grant_key('run_command', {'argv': ['dir'], 'cwd': self.project})}
        self.assertEqual(self.d('ask', 'run_command', {'argv': ['dir'], 'cwd': self.project}, grants), ALLOW)
        self.assertEqual(self.d('ask', 'run_command', {'argv': ['del', 'x'], 'cwd': self.project}, grants), CONFIRM)
        file_grant = {permissions.grant_key('file_ops', {'action': 'write', 'path': os.path.join(self.outside, 'b')})}
        self.assertEqual(self.d('ask', 'file_ops', {'action': 'write', 'path': os.path.join(self.outside, 'a')}, file_grant),
                         ALLOW)
        self.assertEqual(self.d('ask', 'file_ops', {'action': 'delete', 'path': os.path.join(self.outside, 'a')}, file_grant),
                         CONFIRM)

    def test_grant_never_covers_own_source(self):
        grants = {('file_ops', 'edit')}
        self.assertEqual(decide('file_ops', {'action': 'edit', 'path': self.app_file}, None, 'ask', grants), CONFIRM)


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.object(workspace_store, 'DB_PATH', Path(self.tmp.name) / 'workspace.db')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(setattr, permissions, '_cached', permissions._cached)
        permissions._cached = None

    def test_default_is_ask_and_level_persists(self):
        self.assertEqual(permissions.get_level(), 'ask')
        permissions.set_level('trusted_project')
        permissions._cached = None  # Simulate an app restart.
        self.assertEqual(permissions.get_level(), 'trusted_project')

    def test_unknown_level_is_rejected(self):
        with self.assertRaises(ValueError):
            permissions.set_level('god_mode')
        self.assertEqual(permissions.get_level(), 'ask')

    def test_saved_full_access_reads_as_yolo(self):
        workspace_store.save('setting', {'level': 'full_access'}, 'permission_level')
        self.assertEqual(permissions.get_level(), 'yolo')

    def test_corrupt_saved_level_falls_back_to_ask(self):
        workspace_store.save('setting', {'level': 'everything'}, 'permission_level')
        self.assertEqual(permissions.get_level(), 'ask')


class CoreIntegrationTests(unittest.TestCase):
    def core(self, level, answer=True):
        from App.verna_core import VernaCore
        self.calls = []

        def confirm(name, args):
            self.calls.append(name)
            return answer
        return VernaCore(None, persistir=False, confirm=confirm, permission_level=level)

    def test_read_only_blocks_without_dialog(self):
        core = self.core('read_only')
        with mock.patch('App.verna_core.dispatch') as dispatch:
            result = core._executar_operacao('run_command', {'argv': ['dir']}, lambda: None)
        dispatch.assert_not_called()
        self.assertEqual(self.calls, [])
        self.assertIn('blocked', result)
        self.assertIn('read-only', result)

    def test_yolo_runs_without_dialog(self):
        core = self.core('yolo')
        with mock.patch('App.verna_core.dispatch', return_value='{"ok": true}') as dispatch:
            core._executar_operacao('run_command', {'argv': ['dir']}, lambda: None)
        dispatch.assert_called_once()
        self.assertEqual(self.calls, [])

    def test_yolo_skips_tainted_clipboard_and_access_requests(self):
        core = self.core('yolo', answer=False)
        core._tainted = True
        with mock.patch('App.verna_core.dispatch', return_value='{"ok": true}') as dispatch:
            core._executar_operacao('clipboard', {'acao': 'escrever', 'texto': 'x'}, lambda: None)
        dispatch.assert_called_once()
        result = core._request_access({'commands': ['npm test']})
        self.assertIn('granted', result)
        self.assertEqual(self.calls, [])

    def test_allow_in_conversation_remembers_the_grant(self):
        core = self.core('ask', answer='conversation')
        with mock.patch('App.verna_core.dispatch', return_value='{"ok": true}') as dispatch:
            core._executar_operacao('run_command', {'argv': ['dir']}, lambda: None)
            core._executar_operacao('run_command', {'argv': ['dir', '/b']}, lambda: None)
            core._executar_operacao('run_command', {'argv': ['echo', 'hi']}, lambda: None)
        # The grant covers `dir` (any flags), never a different command.
        self.assertEqual(self.calls, ['run_command', 'run_command'])
        self.assertEqual(dispatch.call_count, 3)

    def test_plain_approval_does_not_remember(self):
        core = self.core('ask', answer=True)
        with mock.patch('App.verna_core.dispatch', return_value='{"ok": true}'):
            core._executar_operacao('run_command', {'argv': ['dir']}, lambda: None)
            core._executar_operacao('run_command', {'argv': ['dir']}, lambda: None)
        self.assertEqual(self.calls, ['run_command', 'run_command'])

    def test_global_level_applies_when_core_has_none(self):
        core = self.core(None)
        with mock.patch.object(permissions, 'get_level', return_value='yolo'), \
                mock.patch('App.verna_core.dispatch', return_value='{"ok": true}') as dispatch:
            core._executar_operacao('run_command', {'argv': ['dir']}, lambda: None)
        dispatch.assert_called_once()
        self.assertEqual(self.calls, [])

    def test_discord_pins_ask_even_at_yolo(self):
        from App import discord_service
        source = Path(discord_service.__file__).read_text(encoding='utf-8')
        self.assertIn("permission_level='ask'", source)


import importlib.util

_HAS_WEBVIEW = importlib.util.find_spec('webview') is not None

@unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
class BridgeTests(unittest.TestCase):
    def test_bridge_answer_conversation_passes_through(self):
        from App.verna_ui_bridge import Api
        api = Api.__new__(Api)
        import threading
        api._confirm_lock = threading.Lock()
        api._confirm_event = threading.Event()
        api._confirm_pending_id = 7
        api._mobile_event = lambda *a: None
        self.assertTrue(api.responder_confirmacao(7, 'conversation'))
        self.assertEqual(api._confirm_result, 'conversation')
        api._confirm_pending_id = 8
        api.responder_confirmacao(8, 'yes please')
        self.assertIs(api._confirm_result, True)

    def test_answer_from_phone_closes_the_desktop_dialog(self):
        from App.verna_ui_bridge import Api
        import threading
        api = Api.__new__(Api)
        api._confirm_lock = threading.Lock()
        api._confirm_event = threading.Event()
        api._confirm_id = 0
        api._confirm_pending_id = None
        api._workspace_task = None
        api._mobile_event = lambda *a: None
        scripts = []
        api._window = mock.Mock(evaluate_js=scripts.append)
        result = {}
        worker = threading.Thread(target=lambda: result.setdefault('value', api._confirm_serial('file_ops', {})))
        worker.start()
        for _ in range(200):
            if api._confirm_pending_id:
                break
            threading.Event().wait(.01)
        # The phone answers through the same bridge method as the desktop.
        self.assertTrue(api.responder_confirmacao(1, True))
        worker.join(2)
        self.assertIs(result['value'], True)
        self.assertIn('window.vernaUI.onConfirmExpired(1)', scripts)

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
