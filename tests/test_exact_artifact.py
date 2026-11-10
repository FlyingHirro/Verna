"""Artifact receipts prove exact UTF-8 bytes rather than normalized text."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from tools import verify_artifact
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


if __name__ == '__main__':
    unittest.main()
