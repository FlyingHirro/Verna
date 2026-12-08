"""Schema-unambiguous repair of tool calls small models get slightly wrong.

Repairs never invent values: they convert a value to the type the schema
demands when the conversion is lossless, rename a property or tool to the one
the model evidently meant, and otherwise leave the call alone so validation
reports the real problem.
"""
import json
from pathlib import Path
import tempfile
import unittest

from App.verna_core import VernaCore
from tools import tool_result
from tools.registry import TOOLS
from tools.tool_input_repair import repair


def fix(name, args):
    return repair(name, args, TOOLS)


class ArgumentRepairTests(unittest.TestCase):
    def test_numeric_and_boolean_strings_follow_the_schema(self):
        result = fix('file_ops', {'action': 'grep', 'path': '.', 'regex': '20', 'limit': '20', 'literal': 'True'})
        self.assertEqual(result.args, {'action': 'grep', 'path': '.', 'regex': '20', 'limit': 20, 'literal': True})
        self.assertEqual(result.notes, [])

    def test_lossy_numeric_strings_are_left_for_validation(self):
        for value in ('1.5', '20abc', '', 'NaN'):
            with self.subTest(value=value):
                self.assertEqual(fix('file_ops', {'action': 'list', 'path': '.', 'limit': value}).args['limit'], value)

    def test_stringified_root_arguments_are_decoded(self):
        self.assertEqual(fix('file_ops', '{"action": "read", "path": "a.txt"}').args,
                         {'action': 'read', 'path': 'a.txt'})

    def test_array_fields_accept_stringified_arrays_and_single_items(self):
        self.assertEqual(fix('load_tools', {'names': '["file_ops", "run_command"]'}).args,
                         {'names': ['file_ops', 'run_command']})
        self.assertEqual(fix('load_tools', {'names': 'run_command'}).args, {'names': ['run_command']})

    def test_null_optional_fields_are_dropped_but_required_nulls_stay(self):
        self.assertEqual(fix('file_ops', {'action': 'read', 'path': 'a', 'offset': None}).args,
                         {'action': 'read', 'path': 'a'})
        self.assertEqual(fix('file_ops', {'action': 'read', 'path': None}).args, {'action': 'read', 'path': None})

    def test_enum_values_match_case_insensitively_when_unique(self):
        self.assertEqual(fix('file_ops', {'action': 'Read', 'path': 'a'}).args['action'], 'read')

    def test_nested_edit_entries_are_repaired(self):
        args = fix('file_ops', {'action': 'edit', 'path': 'a', 'edits': [
            {'old_string': 'x', 'new_string': 'y', 'expected_count': '2'}]}).args
        self.assertEqual(args['edits'], [{'find': 'x', 'replacement': 'y', 'expected_count': 2}])

    def test_property_names_from_other_harnesses_are_renamed_with_a_note(self):
        result = fix('file_ops', {'action': 'edit', 'filePath': 'a.py', 'oldString': 'x', 'newString': 'y'})
        self.assertEqual(result.args, {'action': 'edit', 'path': 'a.py', 'find': 'x', 'replacement': 'y'})
        self.assertTrue(any('path' in note and 'filePath' in note for note in result.notes))

    def test_existing_property_is_never_overwritten_by_a_synonym(self):
        args = fix('file_ops', {'action': 'read', 'path': 'real.txt', 'file_path': 'other.txt'}).args
        self.assertEqual(args['path'], 'real.txt')
        self.assertEqual(args['file_path'], 'other.txt')

    def test_unknown_tools_and_arguments_are_left_alone(self):
        result = fix('frobnicate', {'x': '1'})
        self.assertEqual((result.name, result.args, result.notes), ('frobnicate', {'x': '1'}, []))


class ToolAliasTests(unittest.TestCase):
    def test_shell_names_from_other_harnesses_run_as_run_command(self):
        from tools.run_command import git_bash
        bash = {'shell': 'bash'} if git_bash() else {}
        # The shell a model names is the syntax it wrote, so the call keeps that shell.
        for name, shell in (('bash', bash), ('Bash', bash), ('shell', {}), ('powershell', {'shell': 'powershell'})):
            with self.subTest(name=name):
                result = fix(name, {'command': 'dir'})
                self.assertEqual((result.name, result.args), ('run_command', {'command': 'dir', **shell}))
                self.assertIn('run_command', result.notes[0])

    def test_file_tool_names_map_to_file_ops_actions(self):
        cases = {
            ('read_file', json.dumps({'path': 'a'})): {'action': 'read', 'path': 'a'},
            ('Read', json.dumps({'file_path': 'a'})): {'action': 'read', 'path': 'a'},
            ('Edit', json.dumps({'file_path': 'a', 'old_string': 'x', 'new_string': 'y'})):
                {'action': 'edit', 'path': 'a', 'find': 'x', 'replacement': 'y'},
            ('write', json.dumps({'filePath': 'a', 'content': 'hi'})): {'action': 'write', 'path': 'a', 'text': 'hi'},
            ('grep', json.dumps({'pattern': 'foo', 'path': 'src'})): {'action': 'grep', 'path': 'src', 'regex': 'foo'},
            ('glob', json.dumps({'pattern': '**/*.py'})): {'action': 'glob', 'path': '.', 'pattern': '**/*.py'},
            ('list_files', json.dumps({'path': 'src'})): {'action': 'list', 'path': 'src'},
        }
        for (name, args), expected in cases.items():
            with self.subTest(name=name):
                result = fix(name, json.loads(args))
                self.assertEqual((result.name, result.args), ('file_ops', expected))
                self.assertIn('file_ops', result.notes[0])

    def test_tool_name_case_and_separators_are_normalized(self):
        self.assertEqual(fix('File-Ops', {'action': 'list', 'path': '.'}).name, 'file_ops')

    def test_registered_names_are_never_aliased(self):
        schemas = TOOLS + [{'type': 'function', 'function': {'name': 'grep', 'parameters': {
            'type': 'object', 'properties': {'pattern': {'type': 'string'}}}}}]
        result = repair('grep', {'pattern': 'x'}, schemas)
        self.assertEqual((result.name, result.args, result.notes), ('grep', {'pattern': 'x'}, []))

    def test_alias_target_must_be_available(self):
        allowed = [s for s in TOOLS if s['function']['name'] != 'run_command']
        self.assertEqual(repair('bash', {'command': 'dir'}, allowed).name, 'bash')


class CoreRepairIntegrationTests(unittest.TestCase):
    def test_aliased_call_executes_the_real_tool_and_teaches_the_name(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'notes.txt'
            path.write_text('hello world\n', encoding='utf-8')
            core = VernaCore(None, persistir=False)
            core._executar_chamadas([('Read', {'file_path': str(path), 'max_chars': '100'})])
            outcome = tool_result.normalize(core.historico[-1]['content'])
            self.assertTrue(outcome['ok'], outcome)
            self.assertEqual(outcome['data']['text'], 'hello world\n')
            self.assertIn('file_ops', outcome['data']['call_repair'])


class EditShapeRepairTests(unittest.TestCase):
    def test_single_file_path_inside_edits_moves_to_the_top(self):
        result = fix('file_ops', {'action': 'edit', 'edits': [
            {'path': 'a.py', 'find': 'x', 'replacement': 'y', 'expected_revision': 'r0123456789'}]})
        self.assertEqual(result.args, {'action': 'edit', 'path': 'a.py', 'expected_revision': 'r0123456789',
                                       'edits': [{'find': 'x', 'replacement': 'y'}]})
        self.assertIn('path=<file>', result.notes[0])

    def test_edits_naming_several_files_become_files_grouped_in_order(self):
        result = fix('file_ops', {'action': 'edit', 'path': 'src', 'edits': [
            {'path': 'a.py', 'find': 'x', 'replacement': 'y'}, {'path': 'b.py', 'find': 'p', 'replacement': 'q'},
            {'path': 'a.py', 'find': 'z', 'replacement': 'w'}]})
        self.assertEqual(result.args['path'], 'src')
        self.assertEqual(result.args['files'], [
            {'path': 'a.py', 'edits': [{'find': 'x', 'replacement': 'y'}, {'find': 'z', 'replacement': 'w'}]},
            {'path': 'b.py', 'edits': [{'find': 'p', 'replacement': 'q'}]}])
        self.assertNotIn('edits', result.args)
        self.assertIn('files=', result.notes[0])

    def test_conflicting_revisions_for_one_file_are_left_for_validation(self):
        args = {'action': 'edit', 'edits': [
            {'path': 'a.py', 'find': 'x', 'replacement': 'y', 'expected_revision': 'r1'},
            {'path': 'a.py', 'find': 'z', 'replacement': 'w', 'expected_revision': 'r2'}]}
        result = fix('file_ops', json.loads(json.dumps(args)))
        self.assertEqual(result.args, args)
        self.assertEqual(result.notes, [])

    def test_context_lines_above_the_maximum_are_clamped_with_a_note(self):
        result = fix('file_ops', {'action': 'edit', 'path': 'a.py', 'find': 'x', 'replacement': 'y',
                                  'context_lines': 10})
        self.assertEqual(result.args['context_lines'], 3)
        self.assertIn('context_lines is at most 3', result.notes[0])


class ExecuteCodeLanguageTests(unittest.TestCase):
    def test_missing_language_is_inferred_and_reported(self):
        cases = {'import sys\nprint(sys.version)': 'python', 'x = [i * 2 for i in range(3)]': 'python',
                 'ls -la': 'shell', 'dir /b': 'shell', 'python -m unittest discover -s tests': 'shell',
                 'pwd': 'shell', 'git status && git diff': 'shell'}
        for code, language in cases.items():
            with self.subTest(code=code):
                result = fix('execute_code', {'code': code})
                self.assertEqual(result.args['language'], language)
                self.assertTrue(any('language' in note for note in result.notes))

    def test_given_language_is_never_changed(self):
        self.assertEqual(fix('execute_code', {'code': 'ls', 'language': 'python'}).args['language'], 'python')


# Last, so every TestCase above (ExecuteCodeLanguageTests included) is isolated.
from tests.inference_isolation import isolate_module  # noqa: E402
isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
