"""Real filesystem coverage of bounded repository search and atomic editing."""
import hashlib
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import jsonschema

from tools import execution_control, file_ops
from tools import file_editing


class RepositoryFileToolsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / 'module.py'

    def call(self, action, path=None, **args):
        return json.loads(file_ops.run(dict(action=action, path=str(path or self.path), **args)))

    def test_batch_edits_commit_together_with_real_diff_and_hashes(self):
        self.path.write_text('value = 1\nprint(value)\n', encoding='utf-8')
        self.call('read')
        before = hashlib.sha256(self.path.read_bytes()).hexdigest()  # reads no longer echo the hash
        report = self.call('edit', expected_sha256=before, edits=[
            {'find': 'value = 1', 'replacement': 'value = 2'},
            {'find': 'print(value)', 'replacement': 'print(value * 2)'}])
        self.assertEqual(self.path.read_text(), 'value = 2\nprint(value * 2)\n')
        self.assertEqual(report['edits_applied'], 2)
        self.assertEqual(report['before_sha256'], before)
        self.assertEqual(report['sha256'], hashlib.sha256(self.path.read_bytes()).hexdigest())
        self.assertIn('-value = 1', report['diff'])
        self.assertIn('+value = 2', report['diff'])

    def test_short_revision_edits_bind_to_full_content_and_return_new_revision(self):
        self.path.write_bytes(b'one')
        read = self.call('read')
        self.assertRegex(read['revision'], r'^r[0-9a-f]{10}$')
        changed = self.call('edit', find='one', replacement='two', expected_revision=read['revision'])
        self.assertEqual(self.path.read_bytes(), b'two')
        self.call('append', text=' three', expected_revision=changed['revision'])
        self.assertEqual(self.path.read_bytes(), b'two three')

    def test_short_revision_rejects_stale_content_for_every_text_mutation(self):
        self.path.write_bytes(b'original')
        token = self.call('read')['revision']
        self.path.write_bytes(b'outside')
        for action, args in [('write', {'text': 'model', 'overwrite': True}), ('append', {'text': 'model'})]:
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, 'File changed since expected_revision'):
                self.call(action, expected_revision=token, **args)
            self.assertEqual(self.path.read_bytes(), b'outside')
        # A find edit is refused too, with a fresh revision to retry with (the find must still match).
        conflict = self.call('edit', find='outside', replacement='model', expected_revision=token)
        self.assertEqual(conflict['status'], 'conflict')
        self.assertIn('File changed since expected_revision', conflict['error'])
        self.assertNotEqual(conflict['revision'], token)
        self.assertEqual(self.path.read_bytes(), b'outside')

    def test_revision_stale_only_through_own_edits_is_accepted(self):
        self.path.write_bytes(b'one two')
        token = self.call('read')['revision']
        self.call('edit', find='one', replacement='ONE', expected_revision=token)
        # The model reuses the token from before its own edit: nothing else touched the file.
        self.call('edit', find='two', replacement='TWO', expected_revision=token)
        self.assertEqual(self.path.read_bytes(), b'ONE TWO')

    def test_revision_stale_through_an_outside_change_is_still_refused(self):
        self.path.write_bytes(b'one two')
        token = self.call('read')['revision']
        self.call('edit', find='one', replacement='ONE', expected_revision=token)
        self.path.write_bytes(b'ONE two outside')
        conflict = self.call('edit', find='two', replacement='TWO', expected_revision=token)
        self.assertEqual(conflict['status'], 'conflict')
        self.assertEqual(self.path.read_bytes(), b'ONE two outside')

    def test_revision_is_path_bound_and_unknown_refs_require_reread(self):
        self.path.write_bytes(b'one')
        other = self.root / 'other.py'
        other.write_bytes(b'one')
        token = self.call('read')['revision']
        with self.assertRaisesRegex(ValueError, 'different file'):
            self.call('edit', path=other, find='one', replacement='two', expected_revision=token)
        with self.assertRaisesRegex(ValueError, 'Unknown or expired'):
            self.call('edit', find='one', replacement='two', expected_revision='r0000000000')
        with patch.object(file_editing, 'MAX_REVISIONS', 1):
            newer = self.call('read')['revision']
            self.assertNotEqual(newer, token)
            with self.assertRaisesRegex(ValueError, 'Unknown or expired'):
                self.call('edit', find='one', replacement='two', expected_revision=token)
        self.assertEqual(self.path.read_bytes(), b'one')

    def test_preview_revision_describes_existing_bytes_and_sha_stays_supported(self):
        self.path.write_bytes(b'one')
        preview = self.call('edit', find='one', replacement='two', dry_run=True)
        self.call('edit', find='one', replacement='two', expected_revision=preview['revision'])
        self.call('read'); checksum = hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.call('write', text='three', overwrite=True, expected_sha256=checksum)
        self.assertEqual(self.path.read_bytes(), b'three')
        with self.assertRaisesRegex(ValueError, 'omit this optional hash'):
            self.call('edit', find='three', replacement='four', expected_sha256=checksum[:61])

    def test_later_batch_failure_does_not_commit_earlier_edits(self):
        self.path.write_bytes(b'one\ntwo\n')
        with self.assertRaisesRegex(ValueError, 'Edit 2.*file unchanged'):
            self.call('edit', edits=[{'find': 'one', 'replacement': 'ONE'},
                                     {'find': 'absent', 'replacement': 'new'}])
        self.assertEqual(self.path.read_bytes(), b'one\ntwo\n')
        self.assertEqual(list(self.root.glob('*.tmp')), [])

    def test_ambiguous_match_requires_explicit_count(self):
        self.path.write_bytes(b'one one')
        with self.assertRaisesRegex(ValueError, 'found 2 matches'):
            self.call('edit', find='one', replacement='two')
        self.assertEqual(self.path.read_bytes(), b'one one')
        self.assertEqual(self.call('edit', find='one', replacement='two', expected_count=2)['replacements'], 2)
        self.assertEqual(self.path.read_bytes(), b'two two')

    def test_batch_can_build_on_prior_edits(self):
        self.path.write_bytes(b'one')
        self.call('edit', edits=[{'find': 'one', 'replacement': 'two'},
                                 {'find': 'two', 'replacement': 'three'}])
        self.assertEqual(self.path.read_bytes(), b'three')

    def test_batch_match_count_default_and_per_edit_override(self):
        self.path.write_bytes(b'one one two')
        self.call('edit', expected_count=2, edits=[{'find': 'one', 'replacement': 'ONE'},
                                                {'find': 'two', 'replacement': 'TWO', 'expected_count': 1}])
        self.assertEqual(self.path.read_bytes(), b'ONE ONE TWO')

    def test_preview_validates_without_writing(self):
        self.path.write_bytes(b'one\n')
        report = self.call('edit', find='one', replacement='two', dry_run=True)
        self.assertTrue(report['dry_run'])
        self.assertIn('+two', report['diff'])
        self.assertEqual(self.path.read_bytes(), b'one\n')

    def test_edit_preserves_utf8_bom_and_crlf_from_universal_newline_read(self):
        for bom in (b'', b'\xef\xbb\xbf'):
            with self.subTest(bom=bom):
                self.path.write_bytes(bom + b'first\r\nsecond\r\n')
                self.assertEqual(self.call('read')['text'], 'first\nsecond\n')
                self.call('edit', find='first\nsecond', replacement='new\ntext')
                self.assertEqual(self.path.read_bytes(), bom + b'new\r\ntext\r\n')

    def test_stale_read_rejected_for_edit_write_and_append(self):
        self.path.write_bytes(b'initial')
        self.call('read'); checksum = hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.path.write_bytes(b'external change')
        for action, args in [('edit', {'find': 'external', 'replacement': 'model'}),
                             ('write', {'text': 'model', 'overwrite': True}),
                             ('append', {'text': 'model'})]:
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, 'File changed'):
                self.call(action, expected_sha256=checksum, **args)
            self.assertEqual(self.path.read_bytes(), b'external change')

    def test_intervening_edit_during_staging_is_preserved(self):
        self.path.write_bytes(b'one')
        def intervene(_):
            self.path.write_bytes(b'outside edit')
        with patch('tools.file_editing.os.fsync', side_effect=intervene):
            with self.assertRaisesRegex(ValueError, 'changed while preparing'):
                self.call('edit', find='one', replacement='two')
        self.assertEqual(self.path.read_bytes(), b'outside edit')
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_replace_failure_leaves_original_and_no_temporary_file(self):
        self.path.write_bytes(b'one')
        with patch('tools.file_editing.os.replace', side_effect=OSError('disk failure')):
            with self.assertRaises(OSError):
                self.call('edit', find='one', replacement='two')
        self.assertEqual(self.path.read_bytes(), b'one')
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_cancel_after_staging_does_not_commit(self):
        self.path.write_bytes(b'one')
        event = threading.Event()
        with execution_control.scope(execution_control.ExecutionControl(event)):
            with patch('tools.file_editing.os.fsync', side_effect=lambda _: event.set()):
                with self.assertRaises(execution_control.OperationStopped):
                    self.call('edit', find='one', replacement='two')
        self.assertEqual(self.path.read_bytes(), b'one')
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_atomic_create_cannot_clobber_concurrent_file_creation(self):
        real_link = file_editing.os.link
        def race(source, target):
            self.path.write_bytes(b'created outside')
            return real_link(source, target)
        with patch('tools.file_editing.os.link', side_effect=race):
            with self.assertRaises(FileExistsError):
                self.call('write', text='model')
        self.assertEqual(self.path.read_bytes(), b'created outside')
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_write_append_hash_and_no_extra_bom(self):
        written = self.call('write', text='one', encoding='utf-8-sig')
        self.assertEqual(written['chars_written'], 3)
        self.call('append', text='two', encoding='utf-8-sig', expected_sha256=written['sha256'])
        self.assertEqual(self.path.read_bytes(), b'\xef\xbb\xbfonetwo')

    def test_generated_tool_batch_edit_routes_to_creation_skill(self):
        with patch.object(file_ops.write_file, 'PASTA_TOOLS_GERADAS', str(self.root)):
            self.path.write_bytes(b'one')
            reply = file_ops.run({'action': 'edit', 'path': str(self.path),
                                  'edits': [{'find': 'one', 'replacement': 'two'}]})
        self.assertIn('Blocked:', reply)
        self.assertIn('create-tool skill', reply)
        self.assertEqual(self.path.read_bytes(), b'one')

    def test_glob_pagination_is_complete_and_exact_limit_is_not_truncated(self):
        for number in range(7):
            (self.root / f'{number}.py').write_text('value', encoding='utf-8')
        (self.root / 'child').mkdir()
        (self.root / 'child' / 'nested.py').write_text('value', encoding='utf-8')
        entries, offset = [], 0
        while True:
            page = self.call('glob', self.root, pattern='**/*.py', limit=2, offset=offset)
            entries.extend(page['entries'])
            if page['next_offset'] is None:
                self.assertFalse(page['truncated'])
                break
            offset = page['next_offset']
        self.assertEqual(len(entries), 8)
        self.assertEqual(len(set(entries)), 8)

    def test_search_skips_dependency_directories_and_can_include_them(self):
        self.path.write_text('needle', encoding='utf-8')
        (self.root / 'node_modules').mkdir()
        (self.root / 'node_modules' / 'generated.py').write_text('needle', encoding='utf-8')
        found = self.call('grep', self.root, regex='needle', files_only=True)
        self.assertEqual(found['entries'], [str(self.path)])
        found = self.call('grep', self.root, regex='needle', files_only=True, include_ignored=True)
        self.assertEqual(len(found['entries']), 2)

    def test_literal_case_insensitive_matching_with_line_context(self):
        self.path.write_text('before\nHello [world]\nafter\nlast\n', encoding='utf-8')
        page = self.call('grep', regex='hello [WORLD]', literal=True, ignore_case=True, context_lines=1)
        self.assertEqual(page['entries'], [{'path': str(self.path), 'line': 2, 'text': 'Hello [world]',
                                            'before': [{'line': 1, 'text': 'before'}],
                                            'after': [{'line': 3, 'text': 'after'}]}])

    def test_adjacent_context_matches_keep_order_and_page_without_gaps(self):
        self.path.write_text('yes 1\nyes 2\nyes 3\nyes 4\n', encoding='utf-8')
        lines, offset = [], 0
        while True:
            page = self.call('grep', regex='yes', context_lines=3, limit=2, offset=offset)
            lines.extend(entry['line'] for entry in page['entries'])
            if page['next_offset'] is None:
                break
            offset = page['next_offset']
        self.assertEqual(lines, [1, 2, 3, 4])

    def test_search_skips_binary_but_still_searches_undecodable_text(self):
        self.path.write_bytes(b'\x00needle')
        (self.root / 'bad.txt').write_bytes(b'caf\xe9 needle')  # cp1252 text, not UTF-8
        page = self.call('grep', self.root, regex='needle')
        self.assertEqual([Path(e['path']).name for e in page['entries']], ['bad.txt'])
        self.assertIn('�', page['entries'][0]['text'])
        self.assertEqual(page['skipped'], 1)
        self.assertEqual(page['errors'][0]['reason'], 'binary file')

    def test_search_checks_cancellation_while_walking(self):
        self.path.write_text('needle\n' * 1000, encoding='utf-8')
        with patch('tools.execution_control.check', side_effect=[None] * 5 + [execution_control.OperationStopped('cancelled')]):
            with self.assertRaises(execution_control.OperationStopped):
                self.call('grep', self.root, regex='needle')

    def test_search_output_budget_can_be_resumed(self):
        self.path.write_text(('needle ' + 'x' * 1990 + '\n') * 30, encoding='utf-8')
        first = self.call('grep', regex='needle', limit=1000)
        self.assertTrue(first['truncated'])
        self.assertLess(first['next_offset'], 30)
        second = self.call('grep', regex='needle', limit=1000, offset=first['next_offset'])
        self.assertEqual(len(first['entries']) + len(second['entries']), 30)
        self.assertEqual(second['entries'][0]['line'], len(first['entries']) + 1)

    def test_schema_accepts_both_edit_shapes_and_rejects_missing_replacement(self):
        schema = file_ops.SCHEMA['function']['parameters']
        for args in ({'find': 'one', 'replacement': 'two'},
                     {'edits': [{'find': 'one', 'replacement': 'two'}]}):
            jsonschema.validate(dict(action='edit', path=str(self.path), **args), schema)
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate({'action': 'edit', 'path': str(self.path), 'edits': [{'find': 'one'}]}, schema)

    def test_search_time_budget_applies_even_without_matches(self):
        self.path.write_text('absent\n' * 50, encoding='utf-8')
        with patch('tools.repository_search.time.monotonic', side_effect=[0, 0, 0, 16]):
            page = self.call('grep', regex='needle')
        self.assertEqual(page['entries'], [])
        self.assertTrue(page['scan_incomplete'])
        self.assertTrue(page['truncated'])
        self.assertIn('narrow path', page['continuation'])

    def test_empty_directory_walk_also_honors_search_time_budget(self):
        (self.root / 'empty').mkdir()
        with patch('tools.repository_search.time.monotonic', side_effect=[0, 16]):
            page = self.call('glob', self.root)
        self.assertEqual(page['entries'], [])
        self.assertTrue(page['scan_incomplete'])

    def test_no_newline_diff_keeps_added_and_removed_lines_separate(self):
        self.path.write_bytes(b'one')
        report = self.call('edit', find='one', replacement='two')
        self.assertIn('-one\n\\ No newline at end of file\n+two\n', report['diff'])

    def test_path_glob_wildcards_do_not_cross_directory_separators(self):
        for name in ('src/direct.py', 'src/nested/deep.py', 'other/src/wrong.py'):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('value', encoding='utf-8')
        page = self.call('glob', self.root, pattern='src/*.py')
        self.assertEqual(page['entries'], [str(self.root / 'src' / 'direct.py')])
        page = self.call('glob', self.root, pattern='src/**/*.py')
        self.assertEqual(set(page['entries']), {str(self.root / 'src' / 'direct.py'),
                                               str(self.root / 'src' / 'nested' / 'deep.py')})
        self.assertEqual(len(self.call('glob', self.root, pattern='*.py')['entries']), 3)

    def test_globstar_supports_zero_and_multiple_directory_segments(self):
        for name in ('src/file.py', 'src/a/file.py', 'src/a/b/file.py', 'src/a/b/file.txt'):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('value', encoding='utf-8')
        page = self.call('glob', self.root, pattern='src/**/file.py')
        self.assertEqual(len(page['entries']), 3)
        page = self.call('glob', self.root, pattern='src/?/file.[pt]y')
        self.assertEqual(page['entries'], [str(self.root / 'src' / 'a' / 'file.py')])
        page = self.call('glob', self.root, pattern='src\\*\\file.py')
        self.assertEqual(page['entries'], [str(self.root / 'src' / 'a' / 'file.py')])

    @staticmethod
    def windows_permission_error(code):
        error = PermissionError('Windows file operation failed')
        error.winerror = code
        return error

    def test_sharing_or_lock_violation_retries_then_commits(self):
        for code in (32, 33):
            with self.subTest(winerror=code):
                self.path.write_bytes(b'one')
                real_replace = file_editing.os.replace
                calls = []
                def replace(source, destination):
                    calls.append((source, destination))
                    if len(calls) == 1:
                        raise self.windows_permission_error(code)
                    return real_replace(source, destination)
                with patch('tools.file_editing.os.replace', side_effect=replace), \
                     patch('tools.file_editing.execution_control.wait') as wait:
                    self.call('edit', find='one', replacement='two')
                self.assertEqual(len(calls), 2)
                wait.assert_called_once()
                self.assertEqual(self.path.read_bytes(), b'two')

    def test_access_denied_is_not_retried(self):
        self.path.write_bytes(b'one')
        with patch('tools.file_editing.os.replace', side_effect=self.windows_permission_error(5)) as replace, \
             patch('tools.file_editing.execution_control.wait') as wait:
            with self.assertRaises(PermissionError):
                self.call('edit', find='one', replacement='two')
        replace.assert_called_once()
        wait.assert_not_called()
        self.assertEqual(self.path.read_bytes(), b'one')
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_persistent_sharing_violation_has_a_finite_retry_budget(self):
        self.path.write_bytes(b'one')
        with patch('tools.file_editing.os.replace', side_effect=self.windows_permission_error(32)) as replace, \
             patch('tools.file_editing.execution_control.wait') as wait:
            with self.assertRaises(PermissionError):
                self.call('edit', find='one', replacement='two')
        self.assertEqual(replace.call_count, len(file_editing.SHARING_RETRY_DELAYS) + 1)
        self.assertEqual(wait.call_count, len(file_editing.SHARING_RETRY_DELAYS))
        self.assertLess(sum(file_editing.SHARING_RETRY_DELAYS), 1)
        self.assertEqual(self.path.read_bytes(), b'one')
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_cancellation_during_sharing_retry_prevents_commit(self):
        self.path.write_bytes(b'one')
        event = threading.Event()
        with execution_control.scope(execution_control.ExecutionControl(event)):
            with patch('tools.file_editing.os.replace', side_effect=self.windows_permission_error(32)) as replace, \
                 patch('tools.file_editing.execution_control.wait', side_effect=lambda *_: event.set()):
                with self.assertRaises(execution_control.OperationStopped):
                    self.call('edit', find='one', replacement='two')
        replace.assert_called_once()
        self.assertEqual(self.path.read_bytes(), b'one')
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_sharing_retry_rechecks_for_intervening_edits(self):
        self.path.write_bytes(b'one')
        with patch('tools.file_editing.os.replace', side_effect=self.windows_permission_error(32)) as replace, \
             patch('tools.file_editing.execution_control.wait', side_effect=lambda *_: self.path.write_bytes(b'external edit')):
            with self.assertRaisesRegex(ValueError, 'File changed while preparing'):
                self.call('edit', find='one', replacement='two')
        replace.assert_called_once()
        self.assertEqual(self.path.read_bytes(), b'external edit')
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_noop_edit_never_replaces_existing_file(self):
        self.path.write_bytes(b'one')
        with patch('tools.file_editing.os.replace') as replace:
            report = self.call('edit', find='one', replacement='one')
        replace.assert_not_called()
        self.assertFalse(report['changed'])
        self.assertEqual(report['diff'], '')

    def test_windows_access_denied_requires_confirmed_sharing_lock(self):
        temporary, target = Mock(), Mock()
        temporary.stat.return_value.st_file_attributes = 0
        target.stat.return_value.st_file_attributes = 0
        with patch.object(file_editing, 'os', SimpleNamespace(name='nt')):
            with patch('tools.file_editing._windows_delete_access_error', side_effect=[None, 32]) as probe:
                self.assertTrue(file_editing._sharing_violation(self.windows_permission_error(5), temporary, target))
                self.assertEqual(probe.call_count, 2)
            with patch('tools.file_editing._windows_delete_access_error', return_value=5):
                self.assertFalse(file_editing._sharing_violation(self.windows_permission_error(5), temporary, target))

    def test_windows_readonly_attribute_is_never_treated_as_a_transient_lock(self):
        temporary, target = Mock(), Mock()
        temporary.stat.return_value.st_file_attributes = 0
        target.stat.return_value.st_file_attributes = 1  # FILE_ATTRIBUTE_READONLY
        with patch.object(file_editing, 'os', SimpleNamespace(name='nt')), \
             patch('tools.file_editing._windows_delete_access_error') as probe:
            self.assertFalse(file_editing._sharing_violation(self.windows_permission_error(5), temporary, target))
        probe.assert_not_called()

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
