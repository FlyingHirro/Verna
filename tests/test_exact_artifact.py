"""Artifact receipts prove exact UTF-8 bytes rather than normalized text."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from tools import file_ops, verify_artifact
from tools.tool_protocol import validate_arguments


class ExactArtifactTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'report.txt'

    def call(self, text, **extra):
        return json.loads(verify_artifact.run({'path': str(self.path), 'text_equals': text, **extra}))

    def test_exact_lf_file_passes_with_receipt_bound_to_actual_bytes(self):
        raw = 'Résumé: complete\n'.encode('utf-8')
        self.path.write_bytes(raw)
        result = self.call('Résumé: complete\n')
        self.assertTrue(result['passed'])
        self.assertIn('text_equals', result['checks'])
        receipt = verify_artifact.take_receipt(result['receipt_id'])
        self.assertEqual(receipt['sha256'], hashlib.sha256(raw).hexdigest())

    def test_lf_lines_write_and_verify_literal_content_and_line_terminators(self):
        target = str(self.path)
        lines = [r'literal\n', '', 'café']
        args = {'action': 'write', 'path': target, 'lf_lines': lines}
        validate_arguments(args, file_ops.SCHEMA['function']['parameters'])
        file_ops.run(args)
        self.assertEqual(self.path.read_bytes(), 'literal\\n\n\ncafé\n'.encode('utf-8'))
        self.assertTrue(json.loads(verify_artifact.run({'path': target, 'lf_lines': lines}))['passed'])
        with self.assertRaisesRegex(ValueError, 'Choose either'):
            file_ops.run({**args, 'text': 'ambiguous', 'overwrite': True})
        self.path.write_bytes(self.path.read_bytes().rstrip(b'\n'))
        with self.assertRaisesRegex(ValueError, 'Exact UTF-8 text mismatch'):
            verify_artifact.run({'path': target, 'lf_lines': lines})

    def test_missing_trailing_newline_crlf_bom_and_extra_space_rejected(self):
        for raw in (b'complete', b'complete\r\n', b'\xef\xbb\xbfcomplete\n', b'complete \n'):
            with self.subTest(raw=raw):
                self.path.write_bytes(raw)
                with self.assertRaisesRegex(ValueError, 'Exact UTF-8 text mismatch'):
                    self.call('complete\n')

    def test_explicit_crlf_bom_and_empty_file_can_be_verified_exactly(self):
        for text in ('\ufeffcomplete\r\n', ''):
            with self.subTest(text=text):
                self.path.write_bytes(text.encode('utf-8'))
                self.assertTrue(self.call(text)['passed'])

    def test_combined_assertions_all_must_match(self):
        self.path.write_bytes(b'complete\n')
        self.assertTrue(self.call('complete\n', contains='complete',
                                 sha256=hashlib.sha256(self.path.read_bytes()).hexdigest())['passed'])
        with self.assertRaisesRegex(ValueError, 'Expected text not found'):
            self.call('complete\n', contains='missing')
        with self.assertRaisesRegex(ValueError, 'SHA256 mismatch'):
            self.call('complete\n', sha256='0' * 64)

    def test_trailing_newline_rejects_literal_escape_even_when_text_matches(self):
        self.path.write_bytes(br'complete\n')
        exact = self.call(r'complete\n')
        self.assertEqual(exact['terminal_line_ending'], 'literal backslash+n')
        self.assertFalse(exact['has_trailing_newline'])
        with self.assertRaisesRegex(ValueError, r'Terminal newline mismatch.*literal backslash\+n'):
            self.call(r'complete\n', trailing_newline=True)

    def test_terminal_line_ending_is_independently_asserted_and_recorded(self):
        for raw, trailing, ending in ((b'\n', True, 'LF'), (b'\r\n', True, 'CRLF'),
                                      (b'\r', True, 'CR'), (b'', False, 'none')):
            with self.subTest(raw=raw):
                self.path.write_bytes(raw)
                report = json.loads(verify_artifact.run({'path': str(self.path), 'trailing_newline': trailing}))
                receipt = verify_artifact.take_receipt(report['receipt_id'])
                self.assertEqual(receipt['checks'], ['trailing_newline'])
                self.assertIs(receipt['has_trailing_newline'], trailing)
                self.assertEqual(report['terminal_line_ending'], ending)
                self.assertEqual(receipt['terminal_line_ending'], ending)
                self.assertEqual(receipt['sha256'], hashlib.sha256(raw).hexdigest())

    def test_invalid_or_unbounded_literal_and_deletion_combination_rejected(self):
        self.path.write_bytes(b'complete\n')
        for literal in (None, 3, 'x' * (verify_artifact.MAX_EXACT_TEXT_CHARS + 1)):
            with self.subTest(kind=type(literal)), self.assertRaises(ValueError):
                self.call(literal)
        self.path.unlink()
        with self.assertRaisesRegex(ValueError, 'requires exists=true'):
            self.call('complete\n', exists=False)
        with self.assertRaises(ValueError):
            validate_arguments({'path': str(self.path), 'text_equals': 'x' * (verify_artifact.MAX_EXACT_TEXT_CHARS + 1)},
                               verify_artifact.SCHEMA['function']['parameters'])

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
