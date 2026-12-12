"""Persistent task state remains bounded, scoped and inert across restarts."""
import json
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from App.task_checkpoint import (TaskCheckpoint, CheckpointError, CheckpointConflict,
                                 new_state, apply_update, is_resume_request, bound_request)
from tools.task_checkpoint import validate_operation
from tools import conversation_store


class TaskCheckpointTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.database = self.root / 'conversations.sqlite3'
        db = patch.object(conversation_store, 'DB_PATH', str(self.database))
        db.start()
        self.addCleanup(db.stop)
        self.cid = conversation_store.criar_conversa('Durable task')

    def store(self, **kwargs):
        return TaskCheckpoint(kwargs.pop('conversation_id', self.cid),
                              project=kwargs.pop('project', self.root),
                              persist=kwargs.pop('persist', True), **kwargs)

    def state(self):
        state = new_state('Create two artifacts; preserve the exact sentinel ALPHA.')
        state.update(status='paused', constraints=['Preserve ALPHA'],
                     decisions=['Use UTF-8 text'], pending=['Create second artifact'],
                     artifacts=[str(self.root / 'first.txt')],
                     actions=[{'id': 19, 'tool': 'file_ops', 'status': 'ok', 'target': 'first.txt'}],
                     summary='First artifact was created and verified; second remains.',
                     user_updates=['Keep a trailing newline.'],
                     loaded_tools=['file_ops', 'verify_artifact'],
                     failed_mutations={'uncertain': {'tool': 'run_command', 'status': 'timeout'}},
                     failed_attempts={'fingerprint': {'status': 'timeout', 'count': 1, 'uncertain': True}},
                     plan={'plan': [{'step': 'Create first artifact', 'status': 'completed'},
                                    {'step': 'Create second artifact', 'status': 'pending'}]})
        return state

    def test_restored_checkpoint_keeps_original_requirements_results_and_uncertainty(self):
        saved = self.store().save(self.state())
        restored = self.store().load()  # Simulates construction after app restart.
        self.assertEqual(restored, saved)
        self.assertEqual(restored['revision'], 1)
        self.assertEqual(restored['constraints'], ['Preserve ALPHA'])
        self.assertEqual(restored['plan']['plan'][0]['status'], 'completed')
        self.assertTrue(restored['failed_attempts']['fingerprint']['uncertain'])

    def test_other_conversations_projects_and_agents_cannot_load_state(self):
        self.store().save(self.state())
        other = conversation_store.criar_conversa('Another task')
        self.assertIsNone(self.store(conversation_id=other).load())
        self.assertIsNone(self.store(project=self.root / 'another-project').load())
        self.assertIsNone(self.store(agent='child').load())
        child = self.store(agent='child')
        child.save(new_state('Bounded child task'))
        self.assertNotEqual(child.load()['task_id'], self.store().load()['task_id'])

    def test_clearing_wrong_project_cannot_delete_other_project_checkpoint(self):
        self.store().save(self.state())
        self.store(project=self.root / 'different').clear()
        self.assertIsNotNone(self.store().load())
        self.store().clear()
        self.assertIsNone(self.store().load())

    def test_bulk_evidence_round_trips_without_summary_truncation(self):
        for count in (119, 120, 121, 1500):
            with self.subTest(count=count):
                state = self.state()
                state['verification'] = {'root': str(self.root), 'overflow': False,
                    'changes': {str(self.root / f'm{i}.py'): 'f' * 64 for i in range(count)}}
                self.store().save(state)
                restored = self.store().load(state['task_id'])
                self.assertEqual(restored['verification'], state['verification'])

    def test_ephemeral_core_state_does_not_touch_conversation_database(self):
        memory = TaskCheckpoint(self.cid, self.root, persist=False)
        with patch.object(conversation_store, '_conectar', side_effect=AssertionError('Disk access')):
            saved = memory.save(self.state())
            loaded = memory.load()
            self.assertEqual(loaded, saved)
            loaded['constraints'].append('must not mutate store')
            self.assertNotEqual(memory.load()['constraints'], loaded['constraints'])
            memory.clear()
            self.assertIsNone(memory.load())
        self.assertIsNone(self.store().load())

    def test_unknown_conversation_never_creates_a_checkpoint_or_conversation(self):
        missing = self.store(conversation_id=self.cid + 100)
        self.assertIsNone(missing.save(self.state()))
        self.assertIsNone(missing.load())
        self.assertFalse(conversation_store.conversa_existe(self.cid + 100))
        with closing(sqlite3.connect(self.database)) as connection, connection:
            count = connection.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='task_checkpoints'").fetchone()[0]
        self.assertEqual(count, 0)

    def test_deleting_conversation_removes_checkpoint_with_foreign_key(self):
        self.store().save(self.state())
        conversation_store.excluir_conversa(self.cid)
        with closing(sqlite3.connect(self.database)) as connection, connection:
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM task_checkpoints').fetchone()[0], 0)

    def test_legacy_checkpoint_migrates_and_remains_independently_addressable(self):
        legacy = {**self.state(), 'revision': 3}
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute('''CREATE TABLE task_checkpoints (
                conversation_id INTEGER NOT NULL, agent TEXT NOT NULL, project TEXT NOT NULL,
                payload TEXT NOT NULL, revision INTEGER NOT NULL, updated_at REAL NOT NULL,
                PRIMARY KEY(conversation_id,agent))''')
            connection.execute('INSERT INTO task_checkpoints VALUES(?,?,?,?,?,?)',
                (self.cid, 'parent', self.store().project, json.dumps(legacy), legacy['revision'], legacy['updated_at']))
        checkpoints = self.store()
        self.assertEqual(checkpoints.load(legacy=True), legacy)
        another = checkpoints.save(new_state('Another task'), expected_revision=0)
        self.assertEqual(checkpoints.load(legacy['task_id']), legacy)
        self.assertEqual(checkpoints.load(another['task_id']), another)

    def test_stale_revision_does_not_clobber_another_core_progress(self):
        first = self.store()
        initial = first.save(self.state())
        other = self.store()
        second = other.load()
        second['decisions'].append('Newly observed requirement')
        other.save(second, expected_revision=initial['revision'])
        with self.assertRaises(CheckpointConflict):
            first.save(initial, expected_revision=initial['revision'])
        self.assertIn('Newly observed requirement', first.load()['decisions'])

    def test_corrupted_or_unknown_version_state_is_an_explicit_error(self):
        store = self.store()
        saved = store.save(self.state())
        for payload in ('not json', json.dumps({**saved, 'version': 99}), 'x' * 64001):
            with self.subTest(payload=payload[:20]), closing(sqlite3.connect(self.database)) as connection, connection:
                connection.execute('UPDATE task_checkpoints SET payload=?', (payload,))
            with self.assertRaises(CheckpointError):
                store.load()

    def test_oversized_or_invalid_updates_preserve_last_good_state(self):
        store = self.store()
        initial = store.save(self.state())
        for change in ({'summary': 'x' * 6001}, {'original_request': 'x' * 16001},
                       {'user_updates': ['x'] * 13}, {'status': 'invented'}, {'status': []},
                       {'updated_at': float('nan')}):
            with self.subTest(change=list(change)), self.assertRaises(CheckpointError):
                store.save({**initial, **change})
            self.assertEqual(store.load(), initial)

    def test_total_payload_is_bounded_even_when_individual_fields_fit(self):
        state = self.state()
        state.update(original_request='q' * 16000, summary='s' * 6000,
                     constraints=['c' * 800] * 24, decisions=['d' * 800] * 24,
                     pending=['p' * 800] * 24)
        with self.assertRaisesRegex(CheckpointError, 'exceeds'):
            self.store().save(state)

    def test_model_updates_are_progress_data_and_cannot_mark_completion_or_grant_access(self):
        state = self.state()
        updated = apply_update(state, {'action': 'update', 'pending': ['Next observed step'], 'decisions': []})
        self.assertEqual(updated['pending'], ['Next observed step'])
        self.assertEqual(updated['status'], 'paused')
        self.assertEqual(state['pending'], ['Create second artifact'])
        for value in ({'action': 'update', 'status': 'completed'},
                      {'action': 'update', 'permissions': ['execute']},
                      {'action': 'update'}, {'action': 'read', 'pending': []}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                apply_update(state, value)

    def test_verification_obligations_survive_restart_without_trusting_old_receipts(self):
        state = self.state()
        obligation = {'root': str(self.root), 'changes': {str(self.root/'changed.py'): 'a'*64,
                                                       str(self.root/'created.txt'): None},
                      'overflow': False}
        state['verification'] = obligation
        self.store().save(state)
        self.assertEqual(self.store().load()['verification'], obligation)
        for invalid in ({'root': str(self.root), 'changes': {'relative.py': 'a'*64}},
                        {'root': 'relative', 'changes': {}},
                        {'root': str(self.root), 'changes': {str(self.root/'a.py'): 'bad-hash'}},
                        {'root': str(self.root), 'changes': {}, 'test_receipt': {'passed': True}},
                        {'root': str(self.root), 'changes': {}, 'overflow': 'false'}):
            with self.subTest(invalid=invalid), self.assertRaises(CheckpointError):
                self.store().save({**state, 'verification': invalid})

    def test_unicode_user_corrections_are_not_lost_or_reinterpreted(self):
        state = self.state()
        state['user_updates'] = ['Mantenha a restrição: café ☕ e 日本語.', 'Não repita a ação cancelada.']
        self.store().save(state)
        self.assertEqual(self.store().load()['user_updates'], state['user_updates'])

    def test_artifact_digest_evidence_is_persisted_without_accepting_test_receipts(self):
        state = self.state()
        evidence = {'root': str(self.root), 'changes': {str(self.root/'first.txt'): None},
                    'artifacts': {str(self.root/'first.txt'): 'b'*64,
                                  str(self.root/'deleted.txt'): None}}
        state['verification'] = evidence
        self.store().save(state)
        self.assertEqual(self.store().load()['verification'], evidence)
        for invalid in ({'relative.txt': 'b'*64}, {str(self.root/'a.txt'): 'not-a-digest'},
                        {str(self.root/'a.txt'): {'passed': True}},
                        {str(self.root/'bad.txt'): 'b'*63}):
            with self.subTest(invalid_size=len(invalid)), self.assertRaises(CheckpointError):
                self.store().save({**state, 'verification': {**evidence, 'artifacts': invalid}})
        with self.assertRaises(CheckpointError):
            self.store().save({**state, 'verification': {**evidence, 'test_receipts': {'passed': True}}})

    def test_continuation_is_explicit_in_supported_languages(self):
        for request in ('Continue', 'Resume the saved task', 'please continue with the tests',
                        'Retome a tarefa', 'Pode continuar', 'pick up where we left off'):
            with self.subTest(request=request):
                self.assertTrue(is_resume_request(request))
        for request in ('Hello', 'Do not continue', 'What does resume mean?', 'Start a different project', None):
            with self.subTest(request=request):
                self.assertFalse(is_resume_request(request))

    def test_request_excerpt_never_silently_drops_long_corrections(self):
        short = 'Keep the exact spelling café ☕.'
        self.assertEqual(bound_request(short, 800), short)
        long = 'Preserve this requirement. ' * 100
        excerpt = bound_request(long, 800)
        self.assertLessEqual(len(excerpt), 800)
        self.assertTrue(excerpt.startswith('Preserve this requirement.'))
        self.assertIn('Truncated checkpoint excerpt', excerpt)
        self.assertIn('conversation_history', excerpt)
        for limit in (0, 25, True):
            with self.subTest(limit=limit), self.assertRaises(CheckpointError):
                bound_request(long, limit)

    def test_model_selected_resume_requires_exact_task_id_and_never_accepts_state_changes(self):
        self.assertEqual(validate_operation({'action': 'resume', 'task_id': 'observed-id'})['task_id'], 'observed-id')
        for invalid in ({'action': 'resume'}, {'action': 'resume', 'task_id': ' '},
                        {'action': 'resume', 'task_id': 'id', 'pending': []},
                        {'action': 'resume', 'task_id': 'id', 'status': 'completed'},
                        {'action': 'read', 'task_id': ' '},
                        {'action': 'read', 'task_id': 'id', 'pending': []}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_operation(invalid)
        self.assertEqual(validate_operation({'action': 'update', 'task_id': 'id', 'pending': []})['task_id'], 'id')

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
