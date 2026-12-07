"""The explore child runs git probes read-only; shell text is refused without a dialog."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import action_log, execution_control, tool_result


def call(name, args):
    return {'message': {'role': 'assistant', 'content': '', 'tool_calls': [{'function': {'name': name, 'arguments': args}}]}}


def say(text):
    return {'message': {'role': 'assistant', 'content': text}}


class ExploreChildProbes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)
        (self.project / 'a.txt').write_text('hello\n', encoding='utf-8')
        for argv in [['git', 'init', '-q', str(self.project)],
                    ['git', '-C', str(self.project), 'add', 'a.txt'],
                    ['git', '-C', str(self.project), '-c', 'user.email=t@t', '-c', 'user.name=t',
                     'commit', '-m', 'UNIQUE-MARKER-97']]:
            subprocess.run(argv, capture_output=True, timeout=30, check=True)
        audit = tempfile.TemporaryDirectory()
        self.addCleanup(audit.cleanup)
        for patcher in (patch.object(action_log, 'DB_PATH', Path(audit.name) / 'a.sqlite3'),
                        patch('tools.memory.search', side_effect=RuntimeError)):
            patcher.start()
            self.addCleanup(patcher.stop)
        from App.verna_core import VernaCore
        self.asked = []
        self.core = VernaCore(None, persistir=False, confirm=lambda n, a: self.asked.append(n) or True)
        self.core._project_folder = str(self.project)
        self.core._session_folder = str(self.project)
        self.core._action_conversation_id = 'conv-1'

    def run_turn(self, child_script):
        from App.verna_core import VernaCore
        scripts = {'parent': [call('explore', {'task': 'Show the git history', 'path': str(self.project)}),
                              say('done')], 'explore': list(child_script)}

        def fake(core, payload, timeout):
            reply = scripts[core._agent_id].pop(0)
            return reply() if callable(reply) else reply

        with patch.object(VernaCore, '_consultar_com_recuperacao', fake):
            self.core.enviar_mensagem('What commits exist?')
        self.assertEqual(scripts, {'parent': [], 'explore': []})

    def explore_result(self):
        for message in self.core.historico:
            if message.get('role') == 'tool' and message.get('tool_name') == 'explore':
                return tool_result.normalize(message['content'])
        self.fail('no explore result in the parent history')

    def test_git_probe_runs_and_shell_is_refused_without_a_dialog(self):
        self.run_turn([call('run_command', {'argv': ['git', 'log', '--oneline'], 'cwd': str(self.project)}),
                       call('run_command', {'command': 'echo sneaky'}),
                       say('History: one commit.')])
        result = self.explore_result()
        self.assertTrue(result['ok'], result)
        self.assertIn('History: one commit', result['data']['findings'])
        self.assertEqual(result['data']['tool_calls'], 2)
        self.assertTrue(result['data']['steps'][0].startswith('run_command'))
        self.assertTrue(result['data']['failed_calls'], 'the shell call must have failed')
        self.assertEqual(self.asked, [])  # the child never raises a confirmation dialog
        self.assertNotIn('UNIQUE-MARKER-97', json.dumps(self.core.historico))  # git output stays in the child
