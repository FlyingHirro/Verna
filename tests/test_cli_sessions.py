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

    def test_trusted_folder_rejects_home_ancestors_and_system_folders(self):
        home = Path.home()
        self.assertIsNone(cli_sessions.trusted_folder(str(home.parent)))  # e.g. C:\Users
        for variable in ('SystemRoot', 'ProgramFiles', 'ProgramFiles(x86)', 'ProgramData'):
            value = os.environ.get(variable)
            if value:
                self.assertIsNone(cli_sessions.trusted_folder(value), variable)
        with patch.dict(os.environ, {'ProgramData': str(self.root / 'pd')}):
            self.assertIsNone(cli_sessions.trusted_folder(str(self.root / 'pd')))
            self.assertIsNone(cli_sessions.trusted_folder(str(self.root / 'pd' / 'Vendor')))
        proj = home / 'source' / 'proj'
        self.assertEqual(cli_sessions.trusted_folder(str(proj)), cli_sessions.normalize(str(proj)))

    def _caller(self):
        core = VernaCore(None, persistir=False)
        core._session_folder = str(self.root / 'session')
        core._project_folder = str(self.root / 'project')
        return core

    def test_delegated_subagents_inherit_session_and_project_folders(self):
        from App import subagentes
        seen = []

        def capture(agent, instrucao):
            seen.append((type(agent).__name__, agent._session_folder, agent._project_folder))
            return 'ok'

        core = self._caller()
        with patch.object(subagentes.SubAgente, 'executar', capture), \
                patch.object(subagentes.PesquisaProfunda, 'executar', capture):
            core._delegar({'tipo': 'leitura', 'instrucao': 'read the notes'})
            core._delegar({'tipo': 'pesquisa', 'instrucao': 'how disks work', 'profundidade': 'profunda',
                           'salvar_em': str(self.root / 'r.md')})
        expected = (str(self.root / 'session'), str(self.root / 'project'))
        self.assertEqual(seen, [('SubAgente',) + expected, ('PesquisaProfunda',) + expected])

    def test_deep_research_sections_and_report_writer_inherit_folders(self):
        from App import subagentes
        seen = []
        orq = subagentes.PesquisaProfunda(salvar_em=str(self.root / 'report.md'))
        orq._session_folder, orq._project_folder = str(self.root / 'session'), str(self.root / 'project')

        def section(agent, instrucao):
            seen.append(('section', agent._session_folder, agent._project_folder))
            return 'Section text. https://example.com/a'

        def write(writer, name, args, run):
            seen.append(('writer', writer._session_folder, writer._project_folder))
            return 'Arquivo salvo em report.md'

        with patch.object(orq, '_planejar', return_value=[{'titulo': 'A', 'busca': 'a'}]), \
                patch.object(subagentes.SubAgente, 'executar', section), \
                patch.object(VernaCore, '_run_recorded_tool', write):
            orq.executar('how disks work')
        expected = (str(self.root / 'session'), str(self.root / 'project'))
        self.assertEqual(seen, [('section',) + expected, ('writer',) + expected])

    def test_confirmation_gate_uses_session_folder(self):
        from tools.registry import requer_confirmacao
        session = self.root / 'session'
        session.mkdir()
        core = VernaCore(None, persistir=False)
        core._session_folder = str(session)
        workspace = core._permission_workspace()
        inside = core._project_arguments('file_ops', {'action': 'write', 'path': 'notes.txt', 'content': 'x'})
        self.assertEqual(inside['path'], str((session / 'notes.txt').resolve()))
        self.assertFalse(requer_confirmacao('file_ops', inside, workspace))
        outside = {'action': 'write', 'path': str(self.root / 'other' / 'notes.txt'), 'content': 'x'}
        self.assertTrue(requer_confirmacao('file_ops', outside, workspace))
        self.assertTrue(requer_confirmacao('run_command', {'command': 'dir', 'cwd': str(session)}, workspace))
        core._session_folder = str(Path.home())  # Home is never trusted: everything asks.
        self.assertTrue(requer_confirmacao('file_ops', {'action': 'write', 'path': str(Path.home() / 'n.txt')},
                                           core._permission_workspace()))

    def test_verify_artifact_resolves_against_session_folder(self):
        session = self.root / 'session'
        session.mkdir()
        (session / 'out.txt').write_text('hello\n', encoding='utf-8', newline='\n')
        core = VernaCore(None, persistir=False)
        core._session_folder = str(session)
        args = core._project_arguments('verify_artifact', {'path': 'out.txt', 'contains': 'hello'})
        self.assertEqual(args['path'], str((session / 'out.txt').resolve()))
        import json
        from tools import verify_artifact
        result = json.loads(verify_artifact.run(args))
        self.assertTrue(result['passed'])
        self.assertEqual(result['path'], str((session / 'out.txt').resolve()))

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
