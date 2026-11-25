"""Tool results tell the truth about refusals, encodings and why a fetch failed."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from tools import tool_result, text_reader, file_editing, fetch_page, repository_search, registry


class ToolFixTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_write_download_and_fetch_refusals_are_not_success(self):
        cases = {"'C:\\x.txt' já existe. Passe overwrite=true se realmente quer sobrescrever": 'conflict',
                 "Caminho inválido: 'C:\\x' está fora do escopo permitido": 'blocked',
                 "Nenhum conteúdo foi fornecido — use 'dados' (JSON) ou 'conteudo' (texto).": 'error',
                 'Conteúdo grande demais (9 caracteres, limite 5).': 'error',
                 "'https://a' não retornou nenhum conteúdo pra salvar.": 'error',
                 "A página 'https://a' retornou pouco ou nenhum texto extraível (talvez JS).": 'incomplete',
                 'Arquivo salvo em C:\\x.txt (3 caracteres).': 'ok'}
        for text, status in cases.items():
            with self.subTest(text=text):
                self.assertEqual(tool_result.normalize(text)['status'], status)

    def test_lossy_read_says_so_and_edit_explains_the_encoding(self):
        path = self.root / 'legacy.py'
        path.write_bytes('x = "café"\n'.encode('cp1252'))
        page = text_reader.read_text_page(path, {})
        self.assertTrue(page['decoding_errors'])
        self.assertIn("encoding='cp1252'", page['encoding_hint'])
        self.assertNotIn('decoding_errors', text_reader.read_text_page(path, {'encoding': 'cp1252'}))
        with self.assertRaisesRegex(ValueError, 'cp1252'):
            file_editing.edit_text(path, {'find': 'x', 'replacement': 'y'})

    def test_fetch_failure_names_the_http_status(self):
        response = Mock(status_code=404)
        error = requests.HTTPError('404 Client Error: Not Found for url: https://a/b', response=response)
        message = fetch_page._falha('https://a/b', error)
        self.assertIn('404', message)
        self.assertIn('does not exist', message)
        blocked = fetch_page._falha('https://a', requests.HTTPError('403', response=Mock(status_code=403)))
        self.assertIn('fetch_page_js', blocked)

    def test_search_skips_environments_by_marker_and_build_output_by_name(self):
        for folder in ('src', 'myenv', 'dist'):
            (self.root / folder).mkdir()
            (self.root / folder / 'a.py').write_text('needle\n')
        (self.root / 'myenv' / 'pyvenv.cfg').write_text('home = x\n')
        page = repository_search.search(self.root, {'action': 'grep', 'regex': 'needle'})
        names = {Path(e['path']).parent.name for e in page['entries']}
        self.assertEqual(names, {'src'})

    def test_a_broken_generated_tool_is_not_re_executed_until_it_changes(self):
        broken = self.root / 'broken.py'
        broken.write_text('raise RuntimeError("boom")\n')
        with patch.object(registry, 'GENERATED_DIR', str(self.root)), \
             patch.object(registry, '_FAILED_GENERATED', {}), \
             patch.object(registry, 'carregar_tool_gerada', side_effect=RuntimeError('boom')) as load:
            first = registry.refresh_generated_tools()
            second = registry.refresh_generated_tools()
            broken.write_text('raise RuntimeError("still")\n')
            third = registry.refresh_generated_tools()
        self.assertEqual(len(first['errors']), 1)
        self.assertEqual(second['errors'], [])
        self.assertEqual(len(third['errors']), 1)
        self.assertEqual(load.call_count, 2)


if __name__ == '__main__':
    unittest.main()
