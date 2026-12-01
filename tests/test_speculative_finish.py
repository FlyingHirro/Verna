"""Section 5.1: a completion call after other calls ends the turn only if they all succeed."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import action_log


def calls(*items):
    return {'message': {'role': 'assistant', 'content': '', 'tool_calls': [
        {'function': {'name': name, 'arguments': args}} for name, args in items]}}


def finish(text):
    return ('concluir_tarefa_autonoma', {'resumo': text, 'status': 'completed'})


class SpeculativeFinish(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)
        (self.project / 'a.py').write_text('x = 1\n', encoding='utf-8')
        audit = tempfile.TemporaryDirectory()
        self.addCleanup(audit.cleanup)
        for patcher in (patch.object(action_log, 'DB_PATH', Path(audit.name) / 'a.sqlite3'),
                        patch('tools.memory.search', side_effect=RuntimeError)):
            patcher.start()
            self.addCleanup(patcher.stop)
        from App.verna_core import VernaCore
        self.core = VernaCore(None, persistir=False, confirm=lambda n, a: True)
        self.core._project_folder = str(self.project)
        self.rounds = 0

    def turn(self, script):
        from App.verna_core import VernaCore
        script = list(script)

        def fake(core, payload, timeout):
            self.rounds += 1
            return script.pop(0)

        with patch.object(VernaCore, '_consultar_com_recuperacao', fake):
            return self.core.enviar_mensagem('change x')

    def test_a_successful_batch_with_a_finish_ends_in_one_round(self):
        answer = self.turn([calls(('file_ops', {'action': 'edit', 'path': 'a.py', 'find': 'x = 1', 'replacement': 'x = 2'}),
                                  ('run_command', {'argv': [sys.executable, '-c', 'import a; print(a.x)'],
                                                   'expect': {'contains': '2'}}),
                                  finish('x is now 2; checked by importing it.'))])
        self.assertEqual(answer, 'x is now 2; checked by importing it.')
        self.assertEqual(self.rounds, 1)
        self.assertEqual(self.core._turn_outcome['status'], 'completed')

    def test_a_failure_in_the_batch_discards_the_finish_and_continues(self):
        answer = self.turn([
            calls(('file_ops', {'action': 'edit', 'path': 'a.py', 'find': 'x = 9', 'replacement': 'x = 2'}),
                  finish('Done.')),
            {'message': {'role': 'assistant', 'content': 'The text was not there; x is still 1.'}}])
        self.assertEqual(answer, 'The text was not there; x is still 1.')
        self.assertEqual(self.rounds, 2)

    def test_an_unmet_expectation_discards_the_finish(self):
        answer = self.turn([
            calls(('run_command', {'argv': [sys.executable, '-c', 'print(1)'], 'expect': {'contains': '2'}}),
                  finish('Prints 2.')),
            {'message': {'role': 'assistant', 'content': 'It prints 1, not 2.'}}])
        self.assertEqual(answer, 'It prints 1, not 2.')
        self.assertEqual(self.rounds, 2)

    def test_every_call_keeps_a_matching_result_in_history(self):
        self.turn([calls(('file_ops', {'action': 'read', 'path': 'a.py'}), finish('Read it.'))])
        request = next(m for m in self.core.historico if m.get('tool_calls'))
        ids = {c['id'] for c in request['tool_calls']}
        results = {m.get('tool_call_id') for m in self.core.historico if m.get('role') == 'tool'}
        self.assertLessEqual(ids, results)


from tests.inference_isolation import isolate_module  # noqa: E402
isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
