import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from App import cli_sessions
from App.verna_core import VernaCore
from tools import conversation_store as chats, workspace_store as store, permissions


class CliSessionsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for p in (patch.object(chats, 'DB_PATH', str(self.root / 'chats.db')),
                  patch.object(store, 'DB_PATH', self.root / 'workspace.db')):
            p.start()
            self.addCleanup(p.stop)

    def test_bind_and_folder_for(self):
        cid = chats.criar_conversa('a')
        proj = self.root / 'proj'
        cli_sessions.bind(cid, str(proj))
        self.assertEqual(cli_sessions.folder_for(cid), cli_sessions.normalize(str(proj)))
        self.assertIsNone(cli_sessions.folder_for(cid + 99))

    def test_unicode_folder_round_trip(self):
        cid = chats.criar_conversa('a')
        folder = self.root / 'Área de Trabalho' / 'proj ✓'
        cli_sessions.bind(cid, str(folder))
        self.assertEqual(cli_sessions.folder_for(cid), str(folder.resolve()))

    def test_conversations_for_matches_case_insensitively(self):
        cid = chats.criar_conversa('a')
        other = chats.criar_conversa('b')
        cli_sessions.bind(cid, str(self.root / 'Proj'))
        cli_sessions.bind(other, str(self.root / 'elsewhere'))
        ids = [c['id'] for c in cli_sessions.conversations_for(str(self.root / 'proj'))]
        self.assertIn(cid, ids)
        self.assertNotIn(other, ids)

    def test_conversations_for_includes_project_chats_without_duplicates(self):
        cid = chats.criar_conversa('a')
        project = store.save('project', {'name': 'p', 'folder': str(self.root)})
        store.assign(cid, project['id'])
        cli_sessions.bind(cid, str(self.root / 'sub'))
        ids = [c['id'] for c in cli_sessions.conversations_for(str(self.root / 'sub'))]
        self.assertEqual(ids.count(cid), 1)

    def test_enclosing_project_most_specific(self):
        store.save('project', {'name': 'root', 'folder': str(self.root)})
        store.save('project', {'name': 'a', 'folder': str(self.root / 'a')})
        found = cli_sessions.enclosing_project(str(self.root / 'a' / 'b'))
        self.assertEqual(found['folder'], cli_sessions.normalize(str(self.root / 'a')))
        with tempfile.TemporaryDirectory() as outside:
            self.assertIsNone(cli_sessions.enclosing_project(outside))

    def test_trusted_folder_rejects_home_and_drive_root(self):
        self.assertIsNone(cli_sessions.trusted_folder(None))
        self.assertIsNone(cli_sessions.trusted_folder(str(Path.home())))
        self.assertIsNone(cli_sessions.trusted_folder('C:' + os.sep))
        proj = str(self.root / 'proj')
        self.assertEqual(cli_sessions.trusted_folder(proj), cli_sessions.normalize(proj))

    def test_core_working_folder_prefers_project_then_session(self):
        core = VernaCore(None, persistir=False)
        tmp = str(self.root)
        self.assertEqual(core._working_folder(), os.getcwd())
        core._session_folder = tmp
        self.assertEqual(core._working_folder(), tmp)
        core._project_folder = str(self.root / 'p')
        self.assertEqual(core._working_folder(), str(self.root / 'p'))

    def test_trusted_project_uses_session_folder(self):
        core = VernaCore(None, persistir=False)
        core._session_folder = str(self.root)
        self.assertEqual(core._permission_workspace(), cli_sessions.normalize(str(self.root)))
        args = {'action': 'write', 'path': str(self.root / 'x.txt'), 'content': 'x'}
        with permissions.pinned('trusted_project'):
            decision = permissions.decide('file_ops', args, core._permission_workspace())
        self.assertEqual(decision, permissions.ALLOW)
        core._session_folder = str(Path.home())
        self.assertIsNone(core._permission_workspace())

    def test_project_arguments_resolve_against_session_folder(self):
        core = VernaCore(None, persistir=False)
        core._session_folder = str(self.root)
        prepared = core._project_arguments('file_ops', {'action': 'read', 'path': 'a.txt'})
        self.assertEqual(prepared['path'], str((self.root / 'a.txt').resolve()))
        prepared = core._project_arguments('run_command', {'command': 'dir'})
        self.assertEqual(prepared['cwd'], str(self.root))
        core._project_folder = str(self.root / 'p')
        self.assertEqual(core._project_arguments('run_command', {'command': 'dir'})['cwd'], str(self.root / 'p'))

    def test_agent_child_inherits_session_folder(self):
        import json
        from App.agent_team import AgentTeam
        core = VernaCore(None, persistir=False, tool_allowlist={'load_tools', 'file_ops', 'agent_team'})
        core._session_folder = str(self.root)
        team = AgentTeam()
        with patch('App.agent_team.threading.Thread'):
            ids = json.loads(team.handle(core, {'action': 'spawn', 'tasks': ['look']}))['agents']
        self.assertEqual(team.agents[ids[0]]['core']._session_folder, str(self.root))


if __name__ == '__main__':
    unittest.main()
