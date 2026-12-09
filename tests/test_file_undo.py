import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from App.contextual_activity import snapshot
from App.verna_core import VernaCore
from App.workspace_features import WorkspaceFeatures
from tools import action_log, tool_result, workspace_store


class FileUndoTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for target, value in [('tools.action_log.DB_PATH', self.root / 'actions.db'),
                              ('tools.workspace_store.DB_PATH', self.root / 'workspace.db'),
                              ('tools.write_file.RAIZ_PADRAO', str(self.root))]:
            override = patch(target, value)
            override.start()
            self.addCleanup(override.stop)
        self.core = VernaCore(81, persistir=False, confirm=lambda *_: True)
        self.task = self.start_task(81)
        self.api = WorkspaceFeatures()

    def start_task(self, cid):
        task = workspace_store.save('task', {'conversation_id': cid, 'objective': 'Update files',
                                              'started': time.time(), 'status': 'running'})
        self.core._desktop_task_id = task['id']
        return task['id']

    def tool(self, path, name='file_ops', **parameters):
        args = {'path': str(path), **parameters}
        result = self.core._run_recorded_tool(name, args, lambda: self.core._executar_uma_chamada(name, args))
        self.assertTrue(tool_result.normalize(result)['ok'], result)

    def restore(self, *paths, cid=81):
        return self.api.workspace('task_restore_files', {'conversation_id': cid, 'id': self.task,
                                  'files': [os.path.normcase(str(path)) for path in paths]})

    def test_restores_selected_files_original_bytes_and_existence(self):
        edited, created, deleted = (self.root / name for name in ('edited.txt', 'created.txt', 'deleted.bin'))
        edited.write_bytes(b'\xef\xbb\xbfold\r\n')
        deleted.write_bytes(b'\x00\x01\xf1')
        self.tool(edited, action='edit', find='old', replacement='changed')
        self.tool(edited, action='append', text='extra')
        self.tool(created, name='write_file', conteudo='new')
        self.tool(deleted, action='delete')
        self.assertFalse(self.restore(created)['ok'])
        workspace_store.update('task', self.task, {'status': 'completed'})
        observed = snapshot(81)
        self.assertEqual(set(observed['undo_tasks'][0]['files']), {os.path.normcase(str(p)) for p in (edited, created, deleted)})
        self.assertTrue(all(change['undo']['task_id'] == self.task for change in observed['changes']))
        self.assertFalse(self.restore(edited, cid=82)['ok'])
        self.assertFalse(self.restore(edited, self.root / 'not-owned')['ok'])
        result = self.restore(edited, deleted)
        self.assertTrue(result['ok'], result)
        self.assertEqual([f['status'] for f in result['data']['files']], ['restored', 'restored'])
        self.assertEqual(edited.read_bytes(), b'\xef\xbb\xbfold\r\n')
        self.assertEqual(deleted.read_bytes(), b'\x00\x01\xf1')
        self.assertTrue(created.is_file())
        self.assertEqual(self.restore(created)['data']['files'][0]['status'], 'restored')
        self.assertFalse(created.exists())

    def test_partial_conflict_preserves_external_edit_and_restores_independent_file(self):
        revised, clean = (self.root / name for name in ('shared.txt', 'clean.txt'))
        revised.write_bytes(b'original')
        clean.write_bytes(b'original')
        self.tool(revised, action='edit', find='original', replacement='once')
        self.tool(revised, action='edit', find='once', replacement='twice')
        self.tool(clean, action='edit', find='original', replacement='changed')
        workspace_store.update('task', self.task, {'status': 'interrupted'})
        revised.write_bytes(b'external update')
        result = self.restore(revised, clean)
        self.assertTrue(result['ok'], result)
        self.assertEqual([f['status'] for f in result['data']['files']], ['conflict', 'restored'])
        self.assertEqual(revised.read_bytes(), b'external update')
        self.assertEqual(clean.read_bytes(), b'original')

    def test_commits_original_before_dispatch_and_records_effect_even_on_tool_error(self):
        target = self.root / 'partial.txt'
        target.write_bytes(b'original')
        args = {'path': str(target), 'action': 'write', 'text': 'changed', 'overwrite': True}

        def partial_write_then_fail(*_):
            with workspace_store.connect() as conn:
                backup = conn.execute('SELECT state, original FROM file_undo WHERE task_id=?', (self.task,)).fetchone()
                self.assertEqual(tuple(backup), ('pending', b'original'))
            target.write_bytes(b'partially written')
            raise OSError('simulated write error')

        with patch('App.verna_core.dispatch', side_effect=partial_write_then_fail):
            result = self.core._run_recorded_tool('file_ops', args, lambda: self.core._executar_uma_chamada('file_ops', args))
        self.assertEqual(tool_result.normalize(result)['status'], 'error')
        workspace_store.update('task', self.task, {'status': 'error'})
        self.assertEqual(self.restore(target)['data']['files'][0]['status'], 'restored')
        self.assertEqual(target.read_bytes(), b'original')

    def test_dry_runs_and_unsupported_paths_are_not_selectable_and_deletion_cleans_snapshots(self):
        target = self.root / 'source.txt'
        target.write_bytes(b'old')
        self.tool(target, action='edit', find='old', replacement='preview', dry_run=True)
        self.assertEqual(snapshot(81)['undo_tasks'], [])
        self.tool(self.root / 'folder', action='mkdir')
        self.tool(target, action='edit', find='old', replacement='new')
        # A created empty folder is undoable now (it is removed), so nothing is unselectable.
        self.assertEqual(snapshot(81)['undo_tasks'][0]['unavailable'], [])
        workspace_store.delete('task', self.task)
        with workspace_store.connect() as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM file_undo').fetchone()[0], 0)
        other = self.start_task(81)
        self.tool(target, action='append', text='!')
        self.assertEqual(snapshot(81)['undo_tasks'][0]['id'], other)
        workspace_store.discard_conversation_undo(81)
        self.assertEqual(snapshot(81)['undo_tasks'], [])

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())
