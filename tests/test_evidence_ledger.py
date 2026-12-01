"""H3: turn outcomes come from facts (files changed, checks run, failures), never from parsing prose."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import action_log, tool_result


def call(name, args):
    return {'message': {'role': 'assistant', 'content': '', 'tool_calls': [{'function': {'name': name, 'arguments': args}}]}}


def say(text):
    return {'message': {'role': 'assistant', 'content': text}}


class LedgerOutcomes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name)
        audit = tempfile.TemporaryDirectory()
        self.addCleanup(audit.cleanup)
        for patcher in (patch.object(action_log, 'DB_PATH', Path(audit.name) / 'a.sqlite3'),
                        patch('tools.memory.search', side_effect=RuntimeError)):
            patcher.start()
            self.addCleanup(patcher.stop)
        from App.verna_core import VernaCore
        self.core = VernaCore(None, persistir=False, confirm=lambda n, a: True)
        self.core._project_folder = str(self.project)
        self.sent = []

    def turn(self, text, script):
        from App.verna_core import VernaCore
        script = list(script)

        def fake(core, payload, timeout):
            self.sent.append([m.get('content', '') for m in payload['messages'] if m.get('role') == 'user'])
            return script.pop(0)

        with patch.object(VernaCore, '_consultar_com_recuperacao', fake):
            return self.core.enviar_mensagem(text)

    def test_a_created_file_is_a_completed_turn_with_the_file_in_the_ledger(self):
        self.turn('Make a notes.md with milk and eggs', [
            call('file_ops', {'action': 'write', 'path': 'notes.md', 'text': '- milk\n- eggs\n'}),
            say('Created notes.md.')])
        outcome = self.core._turn_outcome
        self.assertEqual(outcome['status'], 'completed')
        self.assertEqual([Path(p).name for p in outcome['ledger']['files_changed']], ['notes.md'])
        self.assertEqual(outcome['ledger']['checks'], [])

    def test_the_next_turn_is_not_told_to_resume_a_finished_task(self):
        self.turn('Make a notes.md', [call('file_ops', {'action': 'write', 'path': 'notes.md', 'text': 'x\n'}),
                                      say('Created notes.md.')])
        self.turn('How many lines?', [say('One.')])
        self.assertFalse(any('Saved unfinished task' in text for text in self.sent[-1]))

    def test_an_edit_then_a_passing_test_run_is_verified(self):
        (self.project / 'calc.py').write_text('def add(a, b):\n    return a - b\n', encoding='utf-8')
        (self.project / 'tests').mkdir()
        (self.project / 'tests' / 'test_calc.py').write_text(
            'import unittest, calc\nclass T(unittest.TestCase):\n    def test_add(self):\n'
            '        self.assertEqual(calc.add(2, 3), 5)\n', encoding='utf-8')
        self.turn('Fix add', [
            call('file_ops', {'action': 'edit', 'path': 'calc.py', 'find': 'a - b', 'replacement': 'a + b'}),
            call('run_tests', {'project': '.'}),
            say('Fixed add; tests pass.')])
        ledger = self.core._turn_outcome['ledger']
        self.assertEqual(self.core._turn_outcome['status'], 'completed')
        self.assertEqual(self.core._turn_outcome['verification'], 'verified')
        self.assertTrue(ledger['checks'][0]['passed'])
        self.assertEqual(ledger['uncovered'], [])

    def test_a_claim_with_no_change_shows_no_files_changed(self):
        self.turn('Crie saida.txt.', [say('Arquivo criado.')])
        outcome = self.core._turn_outcome
        self.assertEqual(outcome['status'], 'completed')
        self.assertEqual(outcome['ledger']['files_changed'], [])
        self.assertEqual(outcome['verification'], 'not_applicable')

    def test_a_failed_change_left_unresolved_is_incomplete(self):
        (self.project / 'a.py').write_text('x = 1\n', encoding='utf-8')
        self.turn('Change x', [
            call('file_ops', {'action': 'edit', 'path': 'a.py', 'find': 'y = 1', 'replacement': 'y = 2'}),
            say('Done.')])
        outcome = self.core._turn_outcome
        self.assertEqual(outcome['status'], 'incomplete')
        self.assertEqual(outcome['ledger']['failed_changes'], 1)

    def test_commands_are_counted_with_their_failures(self):
        self.turn('Run it', [
            call('run_command', {'argv': [sys.executable, '-c', 'print(1)']}),
            call('run_command', {'argv': [sys.executable, '-c', 'raise SystemExit(2)']}),
            say('Ran both.')])
        ledger = self.core._turn_outcome['ledger']
        self.assertEqual((ledger['commands'], ledger['failed_commands']), (2, 1))


class LedgerLine(unittest.TestCase):
    def test_the_tui_line_states_the_facts(self):
        from App.evidence import ledger_line
        self.assertEqual(ledger_line({'files_changed': ['a.py', 'b.py'], 'checks': [
            {'kind': 'tests', 'passed': True, 'tests_run': 42, 'current': True}], 'uncovered': [],
            'commands': 1, 'failed_commands': 0, 'failed_changes': 0}),
            '2 files changed · tests passed (42) on the current files')
        self.assertEqual(ledger_line({'files_changed': ['a.py'], 'checks': [], 'uncovered': ['a.py'],
                                      'commands': 0, 'failed_commands': 0, 'failed_changes': 0}),
                         '1 file changed · no check ran')
        self.assertEqual(ledger_line({'files_changed': [], 'checks': [], 'uncovered': [], 'commands': 0,
                                      'failed_commands': 0, 'failed_changes': 0}), '')


from tests.inference_isolation import isolate_module  # noqa: E402
isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
