"""Undo covers mkdir, move and obvious command mutations."""
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from App.verna_core import VernaCore
from App.workspace_features import WorkspaceFeatures
from tools import tool_result, workspace_store


class FileUndoExtended(unittest.TestCase):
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
        self.task = workspace_store.save('task', {'conversation_id': 81, 'objective': 'Extended undo',
                                                  'started': time.time(), 'status': 'running'})['id']
        self.core._desktop_task_id = self.task
        self.api = WorkspaceFeatures()

    def finish(self):
        workspace_store.update('task', self.task, {'status': 'completed'})

    def tool(self, path, name='file_ops', **parameters):
        args = {'path': str(path), **parameters}
        result = self.core._run_recorded_tool(name, args, lambda: self.core._executar_uma_chamada(name, args))
        self.assertTrue(tool_result.normalize(result)['ok'], result)

    def command(self, name, args):
        result = self.core._run_recorded_tool(name, args, lambda: self.core._executar_uma_chamada(name, args))
        self.assertTrue(tool_result.normalize(result)['ok'], result)

    def restore(self, *paths):
        self.finish()
        result = self.api.workspace('task_restore_files', {'conversation_id': 81, 'id': self.task,
                                                           'files': [os.path.normcase(str(p)) for p in paths]})
        self.assertTrue(result['ok'], result)
        return result

    def repo(self):
        repo = self.root / 'repo'
        repo.mkdir()
        for argv in [['git', 'init', '-q', str(repo)],
                    ['git', '-C', str(repo), '-c', 'user.email=t@t', '-c', 'user.name=t',
                     'commit', '--allow-empty', '-m', 'start']]:
            subprocess.run(argv, capture_output=True, timeout=30, check=True)
        return repo

    def commit_file(self, repo, name, content):
        (repo / name).write_bytes(content)
        subprocess.run(['git', '-C', str(repo), 'add', name], capture_output=True, timeout=30, check=True)
        subprocess.run(['git', '-C', str(repo), '-c', 'user.email=t@t', '-c', 'user.name=t',
                        'commit', '-m', 'add ' + name], capture_output=True, timeout=30, check=True)

    def test_mkdir_is_undone(self):
        folder = self.root / 'newdir'
        self.tool(folder, action='mkdir')
        self.assertTrue(folder.is_dir())
        self.assertEqual([f['status'] for f in self.restore(folder)['data']['files']], ['restored'])
        self.assertFalse(folder.exists())

    def test_move_is_undone(self):
        source, target = self.root / 'a.txt', self.root / 'b.txt'
        source.write_bytes(b'original\n')
        self.tool(source, action='move', destination=str(target))
        self.assertFalse(source.exists())
        self.assertEqual(target.read_bytes(), b'original\n')
        self.assertEqual([f['status'] for f in self.restore(source)['data']['files']], ['restored'])
        self.assertEqual(source.read_bytes(), b'original\n')
        self.assertFalse(target.exists())

    def test_rename_is_undone(self):
        source, target = self.root / 'a.txt', self.root / 'b.txt'
        source.write_bytes(b'keep\n')
        self.tool(source, action='rename', destination=str(target))
        self.assertEqual([f['status'] for f in self.restore(source)['data']['files']], ['restored'])
        self.assertEqual(source.read_bytes(), b'keep\n')
        self.assertFalse(target.exists())

    def test_tracked_deletion_preserves_index_and_working_draft(self):
        repo = self.repo()
        self.commit_file(repo, 'a.txt', b'initial\n')
        file = repo / 'a.txt'
        file.write_bytes(b'staged\n')
        subprocess.run(['git', '-C', str(repo), 'add', 'a.txt'], check=True)
        file.write_bytes(b'unstaged\r\n')
        self.command('execute_code', {'language': 'python', 'cwd': str(repo),
                                      'code': 'from pathlib import Path\nPath("a.txt").unlink()'})
        file.write_bytes(b'later edit')
        self.assertEqual(self.restore(file)['data']['files'][0]['status'], 'conflict')
        self.assertEqual(file.read_bytes(), b'later edit')
        file.unlink()
        self.assertEqual(self.restore(file)['data']['files'][0]['status'], 'restored')
        self.assertEqual(file.read_bytes(), b'unstaged\r\n')
        self.assertEqual(subprocess.check_output(['git', '-C', str(repo), 'show', ':a.txt']), b'staged\n')

    def test_existing_git_undo_rows_need_intact_original_bytes(self):
        path = self.root / 'draft.txt'
        path.write_bytes(b'original draft')
        self.command('execute_code', {'language': 'python', 'cwd': str(self.root),
                                      'code': 'from pathlib import Path\nPath("draft.txt").unlink()'})
        with workspace_store.connect() as conn:
            conn.execute('UPDATE file_undo SET detail=?, original=? WHERE task_id=?',
                         ('{"op":"git","commit":"old"}', b'wrong', self.task))
        self.assertEqual(self.restore(path)['data']['files'][0]['status'], 'conflict')
        self.assertFalse(path.exists())
        with workspace_store.connect() as conn:
            conn.execute('UPDATE file_undo SET original=? WHERE task_id=?', (b'original draft', self.task))
        self.assertEqual(self.restore(path)['data']['files'][0]['status'], 'restored')
        self.assertEqual(path.read_bytes(), b'original draft')

    def test_rm_of_tracked_file_is_restored_from_bytes(self):
        repo = self.repo()
        self.commit_file(repo, 'a.txt', b'committed\n')
        self.command('run_command', {'argv': ['rm', 'a.txt'], 'cwd': str(repo)})
        self.assertFalse((repo / 'a.txt').exists())
        self.assertEqual([f['status'] for f in self.restore(repo / 'a.txt')['data']['files']], ['restored'])
        self.assertEqual((repo / 'a.txt').read_bytes(), b'committed\n')

    def test_python_unlink_of_untracked_file_is_restored_from_bytes(self):
        repo = self.repo()
        loose = repo / 'u.txt'
        loose.write_bytes(b'loose\n')
        self.command('execute_code', {'language': 'python', 'cwd': str(repo),
                                      'code': 'from pathlib import Path\nPath("u.txt").unlink()'})
        self.assertFalse(loose.exists())
        self.assertEqual([f['status'] for f in self.restore(loose)['data']['files']], ['restored'])
        self.assertEqual(loose.read_bytes(), b'loose\n')

    def test_shell_rm_of_a_loose_file_is_restored_from_bytes(self):
        loose = self.root / 'free.txt'
        loose.write_bytes(b'free\n')
        self.command('run_command', {'argv': ['rm', 'free.txt'], 'cwd': str(self.root)})
        self.assertFalse(loose.exists())
        self.assertEqual([f['status'] for f in self.restore(loose)['data']['files']], ['restored'])
        self.assertEqual(loose.read_bytes(), b'free\n')
