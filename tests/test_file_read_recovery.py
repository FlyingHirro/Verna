"""Regression for repeated full source reads and broken compacted tool JSON."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from App.verna_core import VernaCore
from tools import execution_control, file_ops, registry, tool_result
from tools.text_reader import read_text_page


class FileReadRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'source.py'

    def test_both_tools_recover_entire_unicode_file_without_overlap(self):
        content = ('# ação 😀\nprint("hello")\n' * 600) + '# distinctive tail'
        self.path.write_text(content, encoding='utf-8-sig')
        for name, call, extra in [('text_reader', lambda args: json.dumps(read_text_page(Path(args['path']), args)), {}),
                                  ('file_ops', file_ops.run, {'action': 'read'})]:
            with self.subTest(tool=name):
                pages, offset = [], 0
                while True:
                    page = json.loads(call(dict(extra, path=str(self.path), offset=offset, max_chars=997)))
                    self.assertLessEqual(len(page['text']), 997)
                    self.assertEqual(page.get('offset', 0), offset)  # offset 0 is omitted
                    pages.append(page['text'])
                    if page.get('next_offset') is None:  # file_ops omits default-valued fields
                        self.assertFalse(page.get('truncated', False))
                        break
                    self.assertTrue(page['truncated'])
                    offset = page['next_offset']
                self.assertEqual(''.join(pages), content)

    def test_start_line_can_reach_grep_match_after_large_prefix(self):
        self.path.write_text('x' * 140000 + '\nsecond\ntarget definition\n', encoding='utf-8')
        page = read_text_page(self.path, {'start_line': 3})
        self.assertEqual(page['text'], 'target definition\n')
        self.assertEqual(page['offset'], 140008)

    def test_empty_exact_size_and_multibyte_eof_are_not_false_truncation(self):
        for content in ('', 'á' * 16000, 'x' * 16001):
            with self.subTest(size=len(content)):
                self.path.write_text(content, encoding='utf-8')
                page = read_text_page(self.path, {})
                self.assertEqual(page['truncated'], len(content) > 16000)
                self.assertEqual(page['text'], content[:16000])

    def test_eof_offset_and_line_beyond_file(self):
        self.path.write_text('abc\n', encoding='utf-8')
        for args in ({'offset': 9999}, {'start_line': 9999}):
            page = read_text_page(self.path, args)
            self.assertEqual(page['text'], '')
            self.assertIsNone(page['next_offset'])

    def test_invalid_pagination_does_not_silently_restart_at_beginning(self):
        self.path.write_text('text', encoding='utf-8')
        for args in ({'offset': -1}, {'offset': True}, {'offset': '1'}, {'max_chars': 0},
                     {'start_line': 0}, {'offset': 1, 'start_line': 2}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                read_text_page(self.path, args)

    def test_reader_checks_cancellation_during_prefix_scan(self):
        self.path.write_text('x' * 200000, encoding='utf-8')
        with patch('tools.execution_control.check', side_effect=[None, None,
                   execution_control.OperationStopped('cancelled')]):
            with self.assertRaises(execution_control.OperationStopped):
                file_ops.run({'action':'read', 'path': str(self.path), 'offset': 150000})

    def test_missing_arguments_are_actionable_and_never_execute(self):
        with patch.dict(registry._DISPATCH, {'file_ops': lambda _: self.fail('must not execute')}):
            outcome = tool_result.normalize(registry.dispatch('file_ops', {}))
        self.assertEqual(outcome['status'], 'error')
        self.assertEqual(set(outcome['data']['required_parameters']), {'action', 'path'})
        self.assertIn('read', outcome['data']['required_parameters']['action']['enum'])

    def test_core_returns_missing_field_details_before_permission_or_dispatch(self):
        core = VernaCore(None, persistir=False)
        with patch('App.verna_core.dispatch') as dispatch, patch.object(core, '_confirm') as confirm:
            outcome = tool_result.normalize(core._executar_operacao('file_ops', {}, lambda: None))
        self.assertEqual(outcome['status'], 'error')
        self.assertEqual(set(outcome['data']['required_parameters']), {'action', 'path'})
        dispatch.assert_not_called()
        confirm.assert_not_called()

    def test_compaction_preserves_valid_envelope_status_and_recovery(self):
        for status in ('ok', 'error', 'blocked', 'cancelled'):
            with self.subTest(status=status):
                original = tool_result.dumps({'text': '\\"\n' * 15000}, status)
                compacted = tool_result.compact(original, 1300)
                self.assertLessEqual(len(compacted), 1300)
                result = json.loads(compacted)
                self.assertEqual(result['status'], status)
                self.assertEqual(result['ok'], status == 'ok')
                self.assertTrue(result['data']['context_truncated'])
                self.assertIn('action_history', result['data']['recovery'])
                self.assertEqual(tool_result.normalize(compacted), result)
                repeated = json.loads(tool_result.compact(compacted, 900))
                self.assertTrue(result['data']['preview'].startswith(repeated['data']['preview']))

    def test_compacted_source_page_continues_after_visible_text_without_gaps(self):
        content = ('á\\"\n' * 6000) + 'tail'
        self.path.write_text(content, encoding='utf-8')
        first = read_text_page(self.path, {})
        page = tool_result.payload(tool_result.compact(tool_result.dumps(first), 1300))
        self.assertLess(len(page['text']), len(first['text']))
        self.assertEqual(page['next_offset'], len(page['text']))
        recovered = page['text']
        while page['next_offset'] is not None:
            page = read_text_page(self.path, {'offset': page['next_offset']})
            recovered += page['text']
        self.assertEqual(recovered, content)

    def test_actual_history_pruning_keeps_json_readable_and_audit_unchanged(self):
        core = VernaCore(None, persistir=False)
        original = tool_result.dumps({'text': '\\"\n' * 40000, 'truncated': False})
        core.historico.extend([
            {'role': 'assistant', 'content': '', 'tool_calls': [
                {'function': {'name': 'read_file', 'arguments': {'path': str(self.path)}}}]},
            {'role': 'tool', 'tool_name': 'read_file', 'content': original}])
        core.max_historico_tokens = len(json.dumps(core.historico[0], ensure_ascii=False)) // 4 + 625
        core._podar_historico()
        tool_messages = [m for m in core.historico if m['role'] == 'tool']
        self.assertEqual(len(tool_messages), 1)
        result = json.loads(tool_messages[0]['content'])
        self.assertEqual(result['status'], 'ok')
        self.assertTrue(result['data']['context_truncated'])
        self.assertEqual(json.loads(original)['data']['text'], '\\"\n' * 40000)

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
