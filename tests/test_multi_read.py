"""One file_ops read can return several files, so "read these files" costs one model round.

Every extra round makes the model think again from scratch, which dominated
run time in the harness eval. paths=[...] (globs allowed) returns each file with
its own revision under one shared character budget; a missing file fails alone.
"""
import json
from pathlib import Path
import tempfile
import unittest

from App.verna_core import VernaCore
from tools import file_ops, tool_result
from tools.registry import TOOLS
from tools.tool_input_repair import repair


class MultiReadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
        return path

    def read(self, **args):
        return json.loads(file_ops.run(dict(action='read', path=str(self.root), **args)))

    def test_several_files_come_back_in_order_with_their_own_revisions(self):
        self.write('b.py', 'B = 2\n')
        self.write('a.py', 'A = 1\n')
        result = self.read(paths=['b.py', 'a.py'])
        self.assertEqual([Path(f['path']).name for f in result['files']], ['b.py', 'a.py'])
        self.assertEqual([f['text'] for f in result['files']], ['B = 2\n', 'A = 1\n'])
        self.assertTrue(all(f['revision'].startswith('r') for f in result['files']))
        self.assertNotEqual(result['files'][0]['revision'], result['files'][1]['revision'])

    def test_globs_expand_sorted_and_skip_dependency_folders(self):
        for rel in ('shop/tax.py', 'shop/cart.py', 'shop/__init__.py', 'shop/.venv/x.py',
                    'shop/node_modules/y.py', 'shop/__pycache__/z.py', 'shop/notes.txt'):
            self.write(rel, rel + '\n')
        result = self.read(paths=['shop/*.py', 'shop/**/*.py'])
        names = [Path(f['path']).relative_to(self.root).as_posix() for f in result['files']]
        self.assertEqual(names, ['shop/__init__.py', 'shop/cart.py', 'shop/tax.py'])

    def test_budget_is_shared_fairly_and_truncated_files_say_how_to_continue(self):
        self.write('big1.txt', 'x' * 30000)
        self.write('big2.txt', 'y' * 30000)
        self.write('small.txt', 'tiny\n')
        result = self.read(paths=['big1.txt', 'big2.txt', 'small.txt'])
        files = {Path(f['path']).name: f for f in result['files']}
        self.assertEqual(files['small.txt']['text'], 'tiny\n')
        self.assertLessEqual(sum(len(f['text']) for f in result['files']), 40000)
        for name in ('big1.txt', 'big2.txt'):
            self.assertTrue(files[name]['truncated'])
            self.assertEqual(files[name]['next_offset'], len(files[name]['text']))
            self.assertGreater(len(files[name]['text']), 15000)

    def test_missing_file_fails_alone(self):
        self.write('ok.py', 'ok\n')
        result = self.read(paths=['ok.py', 'missing.py'])
        files = {Path(f['path']).name: f for f in result['files']}
        self.assertEqual(files['ok.py']['text'], 'ok\n')
        self.assertIn('error', files['missing.py'])

    def test_file_count_is_capped_and_the_rest_is_reported(self):
        for i in range(25):
            self.write(f'm{i:02d}.py', f'{i}\n')
        result = self.read(paths=['*.py'])
        self.assertEqual(len(result['files']), 20)
        self.assertEqual(len(result['omitted']), 5)

    def test_paths_only_apply_to_read(self):
        with self.assertRaisesRegex(ValueError, 'paths'):
            file_ops.run({'action': 'list', 'path': str(self.root), 'paths': ['a.py']})


class MultiReadCoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        for name in ('one.py', 'two.py'):
            (self.root / name).write_text(f'{name}\n', encoding='utf-8')
        self.core = VernaCore(None, persistir=False)
        self.core._project_folder = str(self.root)

    def last(self):
        return tool_result.normalize(self.core.historico[-1]['content'])

    def test_files_read_together_count_as_read_for_writes(self):
        self.core._executar_chamadas([('file_ops', {'action': 'read', 'path': '.', 'paths': ['one.py', 'two.py']})])
        self.assertTrue(self.last()['ok'], self.last())
        self.core._executar_chamadas([('file_ops', {'action': 'write', 'path': 'two.py', 'text': 'new\n'})])
        self.assertTrue(self.last()['ok'], self.last())
        self.assertEqual((self.root / 'two.py').read_text(encoding='utf-8'), 'new\n')

    def test_change_after_a_multi_read_is_detected(self):
        self.core._executar_chamadas([('file_ops', {'action': 'read', 'path': '.', 'paths': ['one.py', 'two.py']})])
        (self.root / 'one.py').write_text('one.py\nchanged elsewhere\n', encoding='utf-8')
        self.core._executar_chamadas([('file_ops', {'action': 'edit', 'path': 'one.py',
                                                    'find': 'one.py', 'replacement': 'x'})])
        self.assertFalse(self.last()['ok'])
        self.assertIn('changed', json.dumps(self.last()['error']))
        self.assertEqual((self.root / 'one.py').read_text(encoding='utf-8'), 'one.py\nchanged elsewhere\n')


class MultiReadRepairTests(unittest.TestCase):
    def test_missing_base_path_defaults_to_the_project(self):
        result = repair('file_ops', {'action': 'read', 'paths': ['a.py', 'b.py']}, TOOLS)
        self.assertEqual(result.args['path'], '.')

    def test_a_list_of_paths_in_path_becomes_paths(self):
        result = repair('file_ops', {'action': 'read', 'path': ['a.py', 'b.py']}, TOOLS)
        self.assertEqual((result.args['path'], result.args['paths']), ('.', ['a.py', 'b.py']))
        self.assertTrue(result.notes)


class SequentialReadHintTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        for i in range(4):
            (self.root / f'f{i}.py').write_text(f'{i}\n', encoding='utf-8')
        self.core = VernaCore(None, persistir=False)
        self.core._project_folder = str(self.root)

    def read_one(self, name):
        self.core._executar_chamadas([('file_ops', {'action': 'read', 'path': name})])
        return tool_result.normalize(self.core.historico[-1]['content'])['data']

    def test_second_single_read_round_in_a_row_suggests_paths_once(self):
        first, second, third = self.read_one('f0.py'), self.read_one('f1.py'), self.read_one('f2.py')
        self.assertNotIn('hint', first)
        self.assertIn('paths', second['hint'])
        self.assertNotIn('hint', third)

    def test_a_batched_round_or_new_turn_resets_the_count(self):
        self.read_one('f0.py')
        self.core._executar_chamadas([('file_ops', {'action': 'read', 'path': '.', 'paths': ['f1.py', 'f2.py']})])
        self.assertNotIn('hint', self.read_one('f3.py'))
        self.core._reset_repeat_window()
        self.assertNotIn('hint', self.read_one('f0.py'))


# Last, so every TestCase above (SequentialReadHintTests included) is isolated.
from tests.inference_isolation import isolate_module  # noqa: E402
isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
