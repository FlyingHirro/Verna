"""Exercise desktop turn and resume entry points with persisted task records."""
import copy
import json
import sys
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from App.task_checkpoint import TaskCheckpoint, new_state
from App.verna_core import VernaCore
from App.workspace_features import WorkspaceFeatures
from tests.test_context_continuity import answer
from tools import conversation_store, workspace_store, action_log


class DesktopTaskOutcomeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for module, filename in ((conversation_store, 'chat.db'), (workspace_store, 'workspace.db'),
                                 (action_log, 'actions.db')):
            mock = patch.object(module, 'DB_PATH', self.root / filename)
            mock.start()
            self.addCleanup(mock.stop)
        self.cid = conversation_store.criar_conversa('Tarefas')
        self.core = VernaCore(self.cid, persistir=True)
        self.core._project_folder = str(self.root)
        self.bridge = WorkspaceFeatures()
        self.bridge._init_workspace()
        self.bridge._state_lock = threading.RLock()
        self.bridge._envio_lock = threading.Lock()
        self.bridge._window = None
        self.bridge.conversation_id_ativa = self.cid
        self.bridge._obter_core = lambda _: self.core
        self.bridge._execution_tool = lambda *_: None
        self.bridge._confirm_task = lambda *_: True
        self.bridge._interact_task = lambda *_: None
        mock = patch.object(self.core, '_preparar_toolkit', return_value=None)
        mock.start()
        self.addCleanup(mock.stop)
        mock = patch.object(workspace_store, 'project_context', return_value=json.dumps({'folder': str(self.root)}))
        mock.start()
        self.addCleanup(mock.stop)

    def run_task(self, text, responses, *, autonomous=False):
        with patch.object(self.core, '_consultar_com_recuperacao', side_effect=responses) as request:
            returned = self.bridge._run_desktop_task(self.cid, text, autonomous=autonomous)
        task = workspace_store.listing('task')[0]
        self.assertEqual(task['result'], returned)
        return task, request.call_count

    @staticmethod
    def finish(text, status='completed'):
        return answer(name='concluir_tarefa_autonoma', args={'resumo': text, 'status': status})

    def test_error_handling_is_a_delivered_chat_answer_without_retry(self):
        response = 'Error handling for generated files starts with reading the exception.'
        task, calls = self.run_task('Explain file error handling', [answer(response)])
        self.assertEqual(calls, 1)
        self.assertEqual(task['status'], 'completed')
        self.assertTrue(task['response_delivered'])
        self.assertEqual(task['verification'], 'not_applicable')

    def test_a_chat_claim_without_a_change_shows_no_files_in_the_ledger(self):
        # Facts, not wording: nothing was written, so the ledger says so and the turn is not
        # flagged by guessing which file the request "asked for".
        task, calls = self.run_task('Crie saida.txt.', [answer('Arquivo criado.')])
        self.assertEqual(calls, 1)
        self.assertTrue(task['response_delivered'])
        self.assertEqual(task['result'], 'Arquivo criado.')
        self.assertEqual(task['status'], 'completed')
        self.assertEqual(task['verification'], 'not_applicable')
        self.assertEqual(task['ledger']['files_changed'], [])
    def test_an_autonomous_ledger_names_the_file_that_was_actually_written(self):
        wrong = self.root / 'wrong.txt'
        task, calls = self.run_task('Crie saida.txt.', [
            answer(name='file_ops', args={'action': 'write', 'path': str(wrong), 'text': 'wrong'}),
            answer(name='verify_artifact', args={'path': str(wrong), 'text_equals': 'wrong'}),
            self.finish('Arquivo criado.'),
            self.finish('Falta saida.txt', 'incomplete'),
        ], autonomous=True)
        self.assertEqual(calls, 4)
        self.assertEqual((task['status'], task['verification']), ('incomplete', 'unverified'))
        self.assertEqual(task['ledger']['missing_outputs'], [str(self.root.resolve() / 'saida.txt')])
        self.assertEqual(task['ledger']['files_changed'], [str(wrong)])
        self.assertFalse((self.root / 'saida.txt').exists())
    def test_unittest_help_does_not_verify_a_broken_edit(self):
        task, _ = self.run_task('Fix addition', [
            answer(name='file_ops', args={'action': 'write', 'path': 'calc.py', 'text': 'def add(a,b): return a*b'}),
            answer(name='run_command', args={'argv': [sys.executable, '-m', 'unittest', '--help']}),
            self.finish('Checked.'),
            self.finish('Missing tests', 'incomplete'),
        ], autonomous=True)
        self.assertEqual((task['status'], task['verification']), ('incomplete', 'unverified'))
        self.assertEqual(task['ledger']['checks'], [])

    def test_required_output_is_bound_before_writes_and_survives_a_retry(self):
        task, calls = self.run_task('Create "two words.txt".', [
            self.finish('Done.'),
            answer(name='file_ops', args={'action': 'write', 'path': 'two words.txt', 'text': 'saved'}),
            answer(name='verify_artifact', args={'path': 'two words.txt', 'text_equals': 'saved'}),
            self.finish('Done.'),
        ], autonomous=True)
        self.assertEqual((calls, task['status'], task['verification']), (4, 'completed', 'verified'))

    def test_voice_error_does_not_rewrite_the_answer_or_skip_the_summary(self):
        with patch.object(self.bridge, '_voice_turn_finished', create=True, side_effect=RuntimeError('speaker')):
            task, calls = self.run_task('Hello', [answer('Hello!')])
        self.assertEqual((calls, task['status'], task['result']), (1, 'completed', 'Hello!'))
        self.assertIn('voice_error', [e['kind'] for e in task['events']])
        self.assertEqual(workspace_store.get('summary', self.cid)['last_response'], 'Hello!')

    def test_verified_output_with_spaces_excludes_inputs_and_preserved_files(self):
        target = self.root / 'saída final.txt'
        task, calls = self.run_task('Leia entrada.txt e crie `saída final.txt`. Preserve sentinel.txt.', [
            answer(name='file_ops', args={'action': 'write', 'path': str(target), 'text': 'café'}),
            answer(name='verify_artifact', args={'path': str(target), 'text_equals': 'café'}),
            self.finish('Arquivo criado.'),
        ], autonomous=True)
        self.assertEqual(calls, 3)
        self.assertEqual(task['status'], 'completed')
        self.assertEqual(task['verification'], 'verified')
        self.assertEqual(task['evidence'][0]['path'], str(target))
        self.assertIn(str(target), task['verification_detail'])

    def test_text_only_autonomous_explanation_can_complete(self):
        task, calls = self.run_task('Explique como criar arquivos usando Python.',
                                    [self.finish('Use Path.write_text para salvar strings.')], autonomous=True)
        self.assertEqual(calls, 1)
        self.assertEqual(task['status'], 'completed')
        self.assertEqual(task['verification'], 'not_applicable')

    def test_literal_escaped_text_is_valid_without_an_explicit_line_break_requirement(self):
        task, _ = self.run_task(r'Write literal.txt containing the literal characters `\n`.', [
            answer(name='file_ops', args={'action': 'write', 'path': 'literal.txt', 'text': r'\n'}),
            answer(name='verify_artifact', args={'path': 'literal.txt', 'text_equals': r'\n'}),
            self.finish('Created literal.txt.'),
        ], autonomous=True)
        self.assertEqual(task['verification'], 'verified')
        self.assertEqual((self.root / 'literal.txt').read_bytes(), rb'\n')

    def test_workspace_resume_selects_a_even_when_b_is_newer(self):
        first, _ = self.run_task('Objetivo A', [self.finish('Pendente A', 'incomplete')], autonomous=True)
        second, _ = self.run_task('Objetivo B', [self.finish('Pendente B', 'incomplete')], autonomous=True)
        checkpoints = TaskCheckpoint(self.cid, self.root, persist=True)
        saved = checkpoints.load(first['id'])
        saved['pending'] = ['Somente A']
        saved['actions'] = [{'id': 11, 'tool': 'file_ops', 'status': 'ok', 'target': 'A'}]
        checkpoints.save(saved, expected_revision=saved['revision'])
        saved_b = checkpoints.load(second['id'])
        checkpoints.save(saved_b, expected_revision=saved_b['revision'])
        seen = []

        def model(*_, **__):
            seen.append(copy.deepcopy(self.core._task_state))
            return self.finish('Ainda pendente', 'incomplete')

        def inline_worker(*, target, **_):
            return type('InlineThread', (), {'start': staticmethod(target)})()

        with patch('App.workspace_features.threading.Thread', side_effect=inline_worker), \
             patch.object(self.core, '_consultar_com_recuperacao', side_effect=model):
            response = self.bridge.workspace('task_resume', {'id': first['id']})
        self.assertTrue(response['ok'], response)
        self.assertEqual(seen[0]['original_request'], 'Objetivo A')
        self.assertEqual(seen[0]['pending'], ['Somente A'])
        self.assertEqual(seen[0]['actions'][0]['target'], 'A')
        self.assertEqual(checkpoints.load(first['id'])['status'], 'superseded')
        self.assertEqual(checkpoints.load(second['id'])['status'], 'paused')
        source = workspace_store.get('task', first['id'])
        self.assertEqual(source['status'], 'resumed')
        self.assertEqual(checkpoints.load(source['resumed_by'])['original_request'], 'Objetivo A')

    def test_workspace_resume_with_missing_exact_record_fails_before_model(self):
        task = workspace_store.save('task', {'conversation_id': self.cid, 'objective': 'A',
                                              'status': 'incomplete', 'checkpoint_bound': True,
                                              'started': time.time()})
        checkpoints = TaskCheckpoint(self.cid, self.root, persist=True)
        checkpoints.save(new_state('B', task_id='other'))
        with patch.object(self.core, '_consultar_com_recuperacao') as model:
            response = self.bridge.workspace('task_resume', {'id': task['id']})
        self.assertFalse(response['ok'])
        self.assertIn('checkpoint', response['error'])
        model.assert_not_called()
        self.assertEqual(workspace_store.get('task', task['id'])['status'], 'incomplete')

    # `last_turn`: what the chat's "Continuar" button reads about the open conversation.
    def last_turn(self):
        response = self.bridge.workspace('last_turn', {'conversation_id': self.cid})
        self.assertTrue(response['ok'], response)
        return response['data']

    def test_a_new_conversation_has_no_turn_to_continue(self):
        self.assertEqual(self.last_turn(), {'conversation_id': self.cid, 'task_id': None, 'status': None,
                                            'ui_request_id': None, 'ran': False, 'running': False})

    def test_a_stopped_turn_is_reported_until_a_turn_completes(self):
        def stopped(*_, **__):
            self.core._cancelar_autonomo.set()  # The user pressed stop while the model answered.
            return answer('Partial')
        with patch.object(self.core, '_consultar_com_recuperacao', side_effect=stopped):
            self.bridge._run_desktop_task(self.cid, 'Write a long text', ui_request_id=7)
        turn = self.last_turn()
        self.assertEqual((turn['status'], turn['ran'], turn['running'], turn['ui_request_id']),
                         ('cancelled', True, False, 7))
        self.run_task('Continuar', [answer('The rest.')])
        self.assertEqual(self.last_turn()['status'], 'completed')

    def test_newest_started_turn_wins_and_queued_cancellations_did_not_run(self):
        now = time.time()
        newer = workspace_store.save('task', {'conversation_id': self.cid, 'objective': 'B', 'status': 'cancelled',
                                              'events': [], 'started': now})
        # Finishing a resume rewrites the resumed task last; it is still the older turn.
        workspace_store.save('task', {'conversation_id': self.cid, 'objective': 'A', 'status': 'resumed',
                                      'events': [{'kind': 'started'}], 'finished': now - 5, 'started': now - 10})
        turn = self.last_turn()
        self.assertEqual((turn['task_id'], turn['status'], turn['ran']), (newer['id'], 'cancelled', False))
        workspace_store.save('task', {'conversation_id': self.cid + 1, 'objective': 'C', 'status': 'running',
                                      'events': [], 'started': now + 1})
        self.assertFalse(self.last_turn()['running'])
        workspace_store.update('task', newer['id'], {'status': 'queued'})
        self.assertTrue(self.last_turn()['running'])


from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())
