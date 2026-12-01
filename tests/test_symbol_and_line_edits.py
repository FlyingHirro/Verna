"""Edits addressed by line range or Python symbol, so the model never copies old text back.

Copying ``find`` text costs decode tokens on a slow local GPU and is where small
models slip. A numbered read shows ``  12| code``; an edit then names
``lines=[a, b]`` guarded by the read's revision, or ``symbol='Cls.method'``
with the whole new definition. Line endings and encodings are kept exactly as
for find/replacement edits, and a stale revision is refused with the current
lines and a fresh revision, so a retry needs no extra read round.
"""
import json
from pathlib import Path
import re
import tempfile
import unittest

from tools import file_ops
from tools.tool_protocol import validate_arguments

_NUMBERED = re.compile(r'^ *(\d+)\| (.*)$')


class _FileCase(unittest.TestCase):
    name = 'module.py'

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / self.name

    def run_ops(self, **args):
        return json.loads(file_ops.run(dict(path=str(self.path), **args)))

    def write(self, data):
        self.path.write_bytes(data if isinstance(data, bytes) else data.encode('utf-8'))

    def read_revision(self, **args):
        return self.run_ops(action='read', **args)['revision']


class NumberedReadTests(_FileCase):
    name = 'notes.txt'

    def test_plain_read_is_unchanged(self):
        self.write('alpha\nbeta\n')
        self.assertEqual(self.run_ops(action='read')['text'], 'alpha\nbeta\n')

    def test_numbered_read_prefixes_each_line_with_its_number(self):
        self.write('alpha\nbeta\n\ngamma')
        page = self.run_ops(action='read', numbered=True)
        self.assertEqual(page['text'].split('\n'), ['   1| alpha', '   2| beta', '   3| ', '   4| gamma'])
        self.assertIn('revision', page)

    def test_numbered_pages_end_on_whole_lines_and_continue_numbering(self):
        self.write(''.join(f'line {n:02}\n' for n in range(1, 31)))
        seen, offset = [], 0
        for _ in range(30):
            args = {'action': 'read', 'numbered': True, 'max_chars': 50}
            if offset:
                args['offset'] = offset
            page = self.run_ops(**args)
            self.assertLessEqual(len(page['text']), 50)
            for line in page['text'].rstrip('\n').split('\n'):
                number, content = _NUMBERED.match(line).groups()
                self.assertEqual(content, f'line {int(number):02}')
                seen.append(int(number))
            offset = page.get('next_offset')
            if not offset:
                break
        self.assertEqual(seen, list(range(1, 31)))

    def test_numbered_read_from_start_line_and_crlf_file(self):
        self.write(b'one\r\ntwo\r\nthree\r\nfour\r\n')
        page = self.run_ops(action='read', numbered=True, start_line=3)
        self.assertEqual(page['text'], '   3| three\n   4| four\n')

    def test_numbered_multi_read(self):
        self.write('x = 1\n')
        other = Path(self.temp.name) / 'other.txt'
        other.write_text('a\nb\n', encoding='utf-8')
        report = json.loads(file_ops.run({'action': 'read', 'path': self.temp.name,
                                          'paths': ['notes.txt', 'other.txt'], 'numbered': True}))
        self.assertEqual([page['text'] for page in report['files']], ['   1| x = 1\n', '   1| a\n   2| b\n'])


class LineRangeEditTests(_FileCase):
    name = 'notes.txt'

    def test_lines_edit_on_lf_file(self):
        self.write('a\nb\nc\nd\n')
        revision = self.read_revision(numbered=True)
        report = self.run_ops(action='edit', lines=[2, 3], replacement='B\nC1\nC2\n', expected_revision=revision)
        self.assertEqual(self.path.read_bytes(), b'a\nB\nC1\nC2\nd\n')
        self.assertEqual(report['edits_applied'], 1)
        self.assertTrue(report['changed'])
        self.assertIn('+C1', report['diff'])
        self.assertRegex(report['revision'], r'^r[0-9a-f]{10}$')

    def test_lines_edit_on_crlf_file_keeps_crlf(self):
        self.write(b'a\r\nb\r\nc\r\n')
        revision = self.read_revision()
        self.run_ops(action='edit', lines=[2, 2], replacement='B1\nB2', expected_revision=revision)
        self.assertEqual(self.path.read_bytes(), b'a\r\nB1\r\nB2\r\nc\r\n')

    def test_lines_edit_on_mixed_endings_keeps_each_line_ending(self):
        self.write(b'a\r\nb\nc\r\n')
        revision = self.read_revision()
        self.run_ops(action='edit', lines=[1, 2], replacement='x\ny', expected_revision=revision)
        self.assertEqual(self.path.read_bytes(), b'x\r\ny\nc\r\n')

    def test_last_line_without_newline_stays_without_newline(self):
        self.write('a\nb')
        revision = self.read_revision()
        self.run_ops(action='edit', lines=[2, 2], replacement='B\n', expected_revision=revision)
        self.assertEqual(self.path.read_bytes(), b'a\nB')

    def test_insert_before_a_line_and_delete_lines(self):
        self.write('a\nb\nc\n')
        revision = self.run_ops(action='edit', lines=[3, 2], replacement='new',
                                expected_revision=self.read_revision())['revision']
        self.assertEqual(self.path.read_text(encoding='utf-8'), 'a\nb\nnew\nc\n')
        self.run_ops(action='edit', lines=[1, 2], replacement='', expected_revision=revision)
        self.assertEqual(self.path.read_text(encoding='utf-8'), 'new\nc\n')

    def test_insert_at_the_top_of_the_file(self):
        self.write('a\nb\n')
        args = {'action': 'edit', 'path': str(self.path), 'lines': [1, 0], 'replacement': 'top',
                'expected_revision': self.read_revision()}
        validate_arguments(args, file_ops.SCHEMA['function']['parameters'])
        file_ops.run(args)
        self.assertEqual(self.path.read_text(encoding='utf-8'), 'top\na\nb\n')

    def test_lines_edit_requires_expected_revision(self):
        self.write('a\nb\n')
        with self.assertRaisesRegex(ValueError, 'expected_revision'):
            self.run_ops(action='edit', lines=[1, 1], replacement='x')
        self.assertEqual(self.path.read_text(encoding='utf-8'), 'a\nb\n')

    def test_out_of_range_lines_report_the_line_count(self):
        self.write('a\nb\n')
        with self.assertRaisesRegex(ValueError, '2 lines'):
            self.run_ops(action='edit', lines=[2, 5], replacement='x', expected_revision=self.read_revision())

    def test_stale_revision_is_refused_with_current_numbered_lines(self):
        self.write(''.join(f'v{n}\n' for n in range(1, 13)))
        first = self.read_revision()
        self.run_ops(action='edit', lines=[1, 1], replacement='top\nv1', expected_revision=first)
        before = self.path.read_bytes()
        refused = self.run_ops(action='edit', lines=[6, 7], replacement='X', expected_revision=first)
        self.assertEqual(refused['status'], 'conflict')
        self.assertEqual(self.path.read_bytes(), before)
        # Lines 3..10 of the CURRENT file (6-3 .. 7+3), numbered.
        self.assertEqual(refused['current_lines'].split('\n'),
                         [f'{n:>4}| v{n - 1}' for n in range(3, 11)])
        self.assertRegex(refused['revision'], r'^r[0-9a-f]{10}$')
        # The fresh revision lets the model retry at once, without another read.
        self.run_ops(action='edit', lines=[7, 8], replacement='X', expected_revision=refused['revision'])
        self.assertEqual(self.path.read_text(encoding='utf-8').split('\n')[5:9], ['v5', 'X', 'v8', 'v9'])

    def test_conflict_status_reaches_the_tool_envelope(self):
        from tools import tool_result
        self.write('a\nb\n')
        stale = self.read_revision()
        self.write('a\nb\nc\n')
        envelope = tool_result.normalize(file_ops.run({'action': 'edit', 'path': str(self.path), 'lines': [1, 1],
                                                       'replacement': 'x', 'expected_revision': stale}))
        self.assertEqual(envelope['status'], 'conflict')
        self.assertNotIn('1| a', envelope['error']['message'])  # The listing travels once, in data.

    def test_batch_of_two_ranges_applies_bottom_up(self):
        self.write('a\nb\nc\nd\ne\n')
        revision = self.read_revision()
        report = self.run_ops(action='edit', expected_revision=revision, edits=[
            {'lines': [2, 2], 'replacement': 'B1\nB2\nB3'},
            {'lines': [4, 5], 'replacement': 'DE'}])
        self.assertEqual(self.path.read_text(encoding='utf-8'), 'a\nB1\nB2\nB3\nc\nDE\n')
        self.assertEqual(report['edits_applied'], 2)

    def test_overlapping_ranges_are_rejected_and_nothing_is_written(self):
        self.write('a\nb\nc\n')
        with self.assertRaisesRegex(ValueError, 'overlap'):
            self.run_ops(action='edit', expected_revision=self.read_revision(), edits=[
                {'lines': [1, 2], 'replacement': 'x'}, {'lines': [2, 3], 'replacement': 'y'}])
        self.assertEqual(self.path.read_text(encoding='utf-8'), 'a\nb\nc\n')

    def test_mixing_find_and_lines_entries_is_rejected(self):
        self.write('a\nb\n')
        with self.assertRaisesRegex(ValueError, 'mix'):
            self.run_ops(action='edit', expected_revision=self.read_revision(), edits=[
                {'lines': [1, 1], 'replacement': 'x'}, {'find': 'b', 'replacement': 'y'}])
        self.assertEqual(self.path.read_text(encoding='utf-8'), 'a\nb\n')

    def test_dry_run_returns_diff_without_writing(self):
        self.write('a\nb\n')
        report = self.run_ops(action='edit', lines=[2, 2], replacement='B', dry_run=True,
                              expected_revision=self.read_revision())
        self.assertIn('+B', report['diff'])
        self.assertTrue(report['dry_run'])
        self.assertEqual(self.path.read_text(encoding='utf-8'), 'a\nb\n')

    def test_legacy_encoding_bytes_are_preserved(self):
        self.write('café\nold\nné\n'.encode('cp1252'))
        revision = self.read_revision(encoding='cp1252')
        self.run_ops(action='edit', lines=[2, 2], replacement='crème', encoding='cp1252', expected_revision=revision)
        self.assertEqual(self.path.read_bytes(), 'café\ncrème\nné\n'.encode('cp1252'))


STORE = '''import functools


class Store:
    """Keeps items."""

    def __init__(self):
        self.items = []

    @staticmethod
    @functools.cache
    def key(item):
        return item.id

    def save(self):
        return 1

    class Meta:
        async def run(self):
            return 2


def helper():
    return 3
'''


class SymbolEditTests(_FileCase):
    def test_method_with_decorators_is_replaced_whole(self):
        self.write(STORE)
        report = self.run_ops(action='edit', symbol='Store.key',
                              replacement='    @staticmethod\n    def key(item):\n        return item.name\n')
        self.assertEqual(self.path.read_text(encoding='utf-8'), STORE.replace(
            '    @staticmethod\n    @functools.cache\n    def key(item):\n        return item.id\n',
            '    @staticmethod\n    def key(item):\n        return item.name\n'))
        self.assertEqual(report['edits_applied'], 1)
        self.assertIn('-    @functools.cache', report['diff'])

    def test_dedented_replacement_is_reindented_to_the_definition(self):
        self.write(STORE)
        self.run_ops(action='edit', symbol='Store.save', replacement='def save(self):\n    return 2')
        self.assertIn('\n    def save(self):\n        return 2\n\n    class Meta:', self.path.read_text(encoding='utf-8'))

    def test_header_only_dedented_replacement_keeps_body_indent(self):
        self.write(STORE)
        self.run_ops(action='edit', symbol='Store.save', replacement='def save(self):\n        return 5\n')
        self.assertIn('\n    def save(self):\n        return 5\n', self.path.read_text(encoding='utf-8'))

    def test_reindent_follows_a_tab_indented_file(self):
        self.write('class A:\n\tdef f(self):\n\t\treturn 1\n')
        self.run_ops(action='edit', symbol='A.f', replacement='def f(self):\n    return 2\n')
        self.assertEqual(self.path.read_text(encoding='utf-8'), 'class A:\n\tdef f(self):\n\t\treturn 2\n')

    def test_reindent_leaves_multiline_string_contents_alone(self):
        self.write(STORE)
        self.run_ops(action='edit', symbol='Store.save',
                     replacement='def save(self):\n    sql = """\nSELECT 1\n"""\n    return sql\n')
        self.assertIn('    def save(self):\n        sql = """\nSELECT 1\n"""\n        return sql\n',
                      self.path.read_text(encoding='utf-8'))

    def test_nested_class_async_method_and_module_function(self):
        self.write(STORE)
        self.run_ops(action='edit', symbol='Store.Meta.run', replacement='async def run(self):\n    return 20\n')
        self.run_ops(action='edit', symbol='helper', replacement='def helper():\n    return 30\n')
        text = self.path.read_text(encoding='utf-8')
        self.assertIn('\n        async def run(self):\n            return 20\n', text)
        self.assertTrue(text.endswith('\ndef helper():\n    return 30\n'))

    def test_body_only_replacement_is_refused(self):
        self.write(STORE)
        with self.assertRaisesRegex(ValueError, 'whole new definition'):
            self.run_ops(action='edit', symbol='Store.save', replacement='return 2\n')
        self.assertEqual(self.path.read_text(encoding='utf-8'), STORE)

    def test_symbol_replacement_may_lead_with_a_comment(self):
        self.write(STORE)
        self.run_ops(action='edit', symbol='helper', replacement='# Third.\ndef helper():\n    return 3\n')
        self.assertTrue(self.path.read_text(encoding='utf-8').endswith('\n# Third.\ndef helper():\n    return 3\n'))

    def test_unknown_symbol_lists_candidates(self):
        self.write(STORE)
        with self.assertRaises(ValueError) as caught:
            self.run_ops(action='edit', symbol='Store.sav', replacement='def sav(self): pass')
        message = str(caught.exception)
        for name in ('Store.save', 'Store.key', 'Store.Meta.run', 'helper'):
            self.assertIn(name, message)
        self.assertEqual(self.path.read_text(encoding='utf-8'), STORE)

    def test_ambiguous_symbol_lists_line_ranges(self):
        self.write('class A:\n    @property\n    def x(self):\n        return 1\n\n'
                   '    @x.setter\n    def x(self, v):\n        pass\n')
        with self.assertRaisesRegex(ValueError, r'(?s)A\.x.*2-4.*6-8'):
            self.run_ops(action='edit', symbol='A.x', replacement='def x(self): pass')

    def test_file_that_does_not_parse_suggests_find(self):
        self.write('def broken(:\n    pass\n')
        with self.assertRaisesRegex(ValueError, 'find'):
            self.run_ops(action='edit', symbol='broken', replacement='def broken():\n    pass\n')

    def test_symbol_edits_only_apply_to_python_files(self):
        other = Path(self.temp.name) / 'notes.txt'
        other.write_text('def f():\n    pass\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, r'\.py'):
            file_ops.run({'action': 'edit', 'path': str(other), 'symbol': 'f', 'replacement': 'def f(): return 1'})

    def test_symbol_edit_on_crlf_file_keeps_crlf(self):
        self.write(STORE.replace('\n', '\r\n'))
        self.run_ops(action='edit', symbol='Store.save', replacement='def save(self):\n    return 2\n')
        self.assertEqual(self.path.read_bytes(), STORE.replace(
            '    def save(self):\n        return 1\n', '    def save(self):\n        return 2\n')
            .replace('\n', '\r\n').encode('utf-8'))

    def test_symbol_batch_and_dry_run(self):
        self.write(STORE)
        report = self.run_ops(action='edit', dry_run=True, edits=[
            {'symbol': 'helper', 'replacement': 'def helper():\n    return 4\n'},
            {'symbol': 'Store.save', 'replacement': 'def save(self):\n    return 9\n'}])
        self.assertIn('+    return 4', report['diff'])
        self.assertIn('+        return 9', report['diff'])
        self.assertEqual(self.path.read_text(encoding='utf-8'), STORE)

    def test_symbol_edit_is_cheaper_than_find_replacement_for_a_15_line_method(self):
        body = ''.join(f'        total += self.items[{n}] * {n}\n' for n in range(12))
        old = '    def total(self):\n        total = 0\n' + body + '        return total\n'
        self.assertEqual(old.count('\n'), 15)
        source = 'class Cart:\n    def __init__(self):\n        self.items = []\n\n' + old
        new = old.replace('return total', 'return round(total, 2)')
        symbol_args = {'action': 'edit', 'path': str(self.path), 'symbol': 'Cart.total', 'replacement': new}
        find_args = {'action': 'edit', 'path': str(self.path), 'find': old, 'replacement': new}
        self.write(source)
        file_ops.run(symbol_args)
        by_symbol = self.path.read_bytes()
        self.write(source)
        file_ops.run(find_args)
        self.assertEqual(by_symbol, self.path.read_bytes())
        symbol_size, find_size = len(json.dumps(symbol_args)), len(json.dumps(find_args))
        self.assertLess(symbol_size, find_size)
        self.assertLess(symbol_size, find_size * 0.6)


class SchemaTests(unittest.TestCase):
    parameters = file_ops.SCHEMA['function']['parameters']

    def test_new_edit_forms_validate(self):
        for args in ({'action': 'edit', 'path': 'a', 'lines': [1, 2], 'replacement': 'x',
                      'expected_revision': 'r0123456789'},
                     {'action': 'edit', 'path': 'a.py', 'symbol': 'A.f', 'replacement': 'def f(): pass'},
                     {'action': 'edit', 'path': 'a', 'expected_revision': 'r0123456789',
                      'edits': [{'lines': [1, 1], 'replacement': 'x'}, {'lines': [3, 2], 'replacement': 'y'}]},
                     {'action': 'edit', 'path': 'a', 'edits': [{'symbol': 'f', 'replacement': 'def f(): pass'}]},
                     {'action': 'edit', 'path': 'a', 'find': 'x', 'replacement': 'y'},
                     {'action': 'read', 'path': 'a', 'numbered': True}):
            with self.subTest(args=args):
                validate_arguments(args, self.parameters)

    def test_lines_without_revision_or_replacement_fail_validation(self):
        for args in ({'action': 'edit', 'path': 'a', 'lines': [1, 2], 'replacement': 'x'},
                     {'action': 'edit', 'path': 'a', 'lines': [1, 2], 'expected_revision': 'r0123456789'},
                     {'action': 'edit', 'path': 'a', 'symbol': 'f'},
                     {'action': 'edit', 'path': 'a', 'lines': [1], 'replacement': 'x',
                      'expected_revision': 'r0123456789'}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                validate_arguments(args, self.parameters)


class CoreConflictTests(unittest.TestCase):
    """Through the agent loop: an external change after the read still yields the
    current lines and a fresh revision, not a bare 'reread' refusal."""

    def setUp(self):
        from App.verna_core import VernaCore
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.path = self.root / 'notes.txt'
        self.path.write_text('a\nb\nc\n', encoding='utf-8')
        self.core = VernaCore(None, persistir=False)
        self.core._project_folder = str(self.root)

    def call(self, args):
        from tools import tool_result
        self.core._executar_chamadas([('file_ops', dict(args, path=str(self.path)))])
        return tool_result.normalize(self.core.historico[-1]['content'])

    def test_external_change_returns_current_lines_and_retry_succeeds(self):
        read = self.call({'action': 'read', 'numbered': True})
        self.assertTrue(read['ok'], read)
        self.path.write_text('zero\na\nb\nc\n', encoding='utf-8')
        refused = self.call({'action': 'edit', 'lines': [2, 2], 'replacement': 'B',
                             'expected_revision': read['data']['revision']})
        self.assertEqual(refused['status'], 'conflict', refused)
        self.assertIn('   2| a', refused['data']['current_lines'])
        retried = self.call({'action': 'edit', 'lines': [3, 3], 'replacement': 'B',
                             'expected_revision': refused['data']['revision']})
        self.assertTrue(retried['ok'], retried)
        self.assertEqual(self.path.read_text(encoding='utf-8'), 'zero\na\nB\nc\n')


from tests.inference_isolation import isolate_module  # noqa: E402
isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
