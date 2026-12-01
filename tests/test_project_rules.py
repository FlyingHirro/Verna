"""H4: AGENTS.md / VERNA.md / CLAUDE.md in the project are loaded once and kept cache-stable."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import action_log


class ProjectRules(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / 'repo'
        (self.repo / '.git').mkdir(parents=True)
        (self.repo / 'AGENTS.md').write_text('Use pytest -q for tests. ROOT-RULE', encoding='utf-8')
        self.sub = self.repo / 'pkg'
        self.sub.mkdir()
        (self.sub / 'VERNA.md').write_text('Lesson: keep functions pure. SUB-RULE', encoding='utf-8')

    def test_discovery_walks_from_the_repo_root_to_the_folder(self):
        from App.project_rules import discover
        found = discover(self.sub)
        self.assertEqual([path.name for path, _ in found], ['AGENTS.md', 'VERNA.md'])

    def test_claude_md_is_a_fallback_only_where_there_is_no_agents_md(self):
        from App.project_rules import discover
        (self.repo / 'CLAUDE.md').write_text('CLAUDE-RULE', encoding='utf-8')
        (self.sub / 'CLAUDE.md').write_text('SUB-CLAUDE', encoding='utf-8')
        names = [(path.parent.name, path.name) for path, _ in discover(self.sub)]
        self.assertNotIn(('repo', 'CLAUDE.md'), names)
        self.assertIn(('pkg', 'CLAUDE.md'), names)

    def test_the_app_guide_is_never_loaded_twice(self):
        from App.project_rules import discover
        from App.harness import HARNESS_PATH
        self.assertNotIn(HARNESS_PATH.resolve(), [path.resolve() for path, _ in discover(HARNESS_PATH.parent)])

    def test_a_terminal_session_sends_the_rules_and_keeps_them_stable_across_turns(self):
        from App.verna_core import VernaCore
        from App.harness import merge_system_messages
        from App.prompt_context import messages_for_request
        sent = []

        def fake(self, payload, timeout):
            sent.append(merge_system_messages(messages_for_request(payload['messages'], self._mensagem_tarefa)))
            return {'message': {'role': 'assistant', 'content': 'ok'}}

        with tempfile.TemporaryDirectory() as audit, patch.object(action_log, 'DB_PATH', Path(audit) / 'a.sqlite3'), \
                patch.object(VernaCore, '_consultar_com_recuperacao', fake), \
                patch('tools.memory.search', side_effect=RuntimeError):
            core = VernaCore(None, persistir=False)
            core._session_folder = str(self.sub)
            core.enviar_mensagem('first')
            core.enviar_mensagem('second')
        first, second = sent
        text = ' '.join(str(m.get('content')) for m in first)
        self.assertIn('ROOT-RULE', text)
        self.assertIn('SUB-RULE', text)
        rules_index = next(i for i, m in enumerate(first) if 'ROOT-RULE' in str(m.get('content')))
        self.assertEqual(first[:rules_index + 1], second[:rules_index + 1])


from tests.inference_isolation import isolate_module  # noqa: E402
isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
