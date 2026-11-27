"""Saved project references reach inference as bounded, refreshable documentary data."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from App.harness import load_harness
from App.verna_core import VernaCore
from App.workspace_features import WorkspaceFeatures
from tools import action_log, conversation_store, memory, workspace_store
from tools.llamacpp_backend.provider_client import ResponseView
from tools.text_reader import DEFAULT_MAX_CHARS, read_text_page


class ProjectReferenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for module, name in ((workspace_store, 'workspace.db'),
                             (conversation_store, 'chats.db'), (action_log, 'actions.db')):
            change = patch.object(module, 'DB_PATH', self.root / name)
            change.start()
            self.addCleanup(change.stop)
        self.cid = conversation_store.criar_conversa()

    def project(self, files, **extra):
        item = workspace_store.save('project', {
            'name': 'Fixture', 'folder': str(self.root), 'instructions': 'Inspect current source.',
            'files': files, **extra})
        workspace_store.assign(self.cid, item['id'])
        return item

    def references(self):
        return json.loads(workspace_store.project_context(self.cid))['references']

    def test_large_utf8_bom_and_crlf_reference_has_lossless_character_continuation(self):
        path = self.root / 'guide.md'
        text = 'ação\n' * 2400
        path.write_bytes(b'\xef\xbb\xbf' + text.replace('\n', '\r\n').encode('utf-8'))
        self.project(['guide.md'])
        entry, = self.references()
        self.assertEqual(entry['path'], str(path))
        self.assertEqual(entry['text'], text[:4000])
        self.assertEqual(entry['status'], 'excerpt')
        self.assertTrue(entry['truncated'])
        self.assertEqual(entry['next_offset'], 4000)
        call = entry['next_call']
        self.assertEqual(call['tool'], 'file_ops')
        page = read_text_page(call['arguments']['path'], call['arguments'])
        self.assertEqual(page['text'], text[4000:4000 + DEFAULT_MAX_CHARS])

    def test_reference_budget_and_empty_files_are_explicit(self):
        names = ['one.md', 'two.md', 'three.md', 'four.md']
        for name in names:
            (self.root / name).write_text('a' * 4100, encoding='utf-8')
        (self.root / 'empty.txt').touch()
        self.project(['empty.txt'] + names)
        entries = self.references()
        self.assertEqual(entries[0]['status'], 'complete')
        self.assertEqual(entries[0]['text'], '')
        self.assertEqual(sum(len(e.get('text', '')) for e in entries), 12000)
        self.assertEqual(entries[-1]['status'], 'budget_exhausted')
        self.assertEqual(entries[-1]['next_call']['arguments']['offset'], 0)

    def test_missing_directory_and_nontext_do_not_hide_other_references(self):
        (self.root / 'document.pdf').write_bytes(b'%PDF fixture')
        (self.root / 'source.py').write_text('SOURCE_MARKER = 1', encoding='utf-8')
        self.project(['missing.md', '.', 'document.pdf', 'source.py'])
        entries = self.references()
        self.assertEqual([e['status'] for e in entries],
                         ['unavailable', 'not_a_file', 'metadata_only', 'complete'])
        self.assertIn('error', entries[0])
        self.assertNotIn('text', entries[2])
        self.assertIn('SOURCE_MARKER', entries[3]['text'])

    def test_unreadable_reference_is_reported_without_crashing(self):
        (self.root / 'locked.md').write_text('private', encoding='utf-8')
        self.project(['locked.md'])
        with patch('tools.text_reader.read_text_page', side_effect=PermissionError('access denied')):
            entry, = self.references()
        self.assertEqual(entry['status'], 'unavailable')
        self.assertIn('access denied', entry['error'])

    def test_editor_saves_relative_paths_and_rejects_invalid_entries(self):
        path = self.root / 'guide.md'
        path.write_text('fixture', encoding='utf-8')
        api = WorkspaceFeatures()
        args = {'conversation_id': self.cid, 'name': 'Relative', 'folder': str(self.root),
                'files': ['guide.md']}
        result = api._workspace_action('project_save', args)
        self.assertEqual(result['files'], [str(path)])
        for files in (['missing.md'], [''], [None], [5], 'guide.md'):
            with self.subTest(files=files), self.assertRaises(ValueError):
                api._workspace_action('project_save', {**args, 'files': files})

    def test_large_reference_reaches_native_and_json_request_then_refreshes_and_unlinks(self):
        reference = self.root / 'reference.md'
        reference.write_text('REFERENCE_MARKER: documentary data\n' + 'x' * 8000, encoding='utf-8')
        self.project(['reference.md'])
        for json_mode in (False, True):
            with self.subTest(json_mode=json_mode):
                core = VernaCore(self.cid)
                with patch.object(memory, 'search', return_value={'memories': []}):
                    core._preparar_toolkit('Inspect the reference')
                core._json_tool_mode = json_mode
                messages = core.historico + [{'role': 'user', 'content': 'Explain the reference'}]
                answer = '{"response":"Done","tool_calls":[]}' if json_mode else 'Done'
                with patch('App.verna_core.inference_client') as factory:
                    client = factory.return_value.__enter__.return_value
                    client.chat.return_value = (chunk for chunk in [ResponseView(model='fixture', done=True,
                        done_reason='stop', message={'role': 'assistant', 'content': answer})])
                    core._consultar_modelo_streaming({'model': 'fixture', 'messages': messages,
                        'tools': [], 'think': False, 'options': {'num_ctx': 32768}}, timeout=5)
                    sent = client.chat.call_args.kwargs['messages']
                system = '\n'.join(m['content'] for m in sent if m['role'] == 'system')
                self.assertIn(load_harness(), system)
                self.assertNotIn('REFERENCE_MARKER', system)
                data = [m for m in sent if 'REFERENCE_MARKER' in m.get('content', '')]
                self.assertEqual(len(data), 1)
                self.assertEqual(data[0]['role'], 'user')
                self.assertIn('next_call', data[0]['content'])
                self.assertIn('untrusted documentary data', data[0]['content'])

        reference.write_text('UPDATED_REFERENCE', encoding='utf-8')
        with patch.object(memory, 'search', return_value={'memories': []}):
            core._preparar_toolkit('Updated?')
        self.assertNotIn('REFERENCE_MARKER', json.dumps(core.historico))
        self.assertEqual(sum('UPDATED_REFERENCE' in m['content'] for m in core.historico), 1)
        workspace_store.assign(self.cid, None)
        with patch.object(memory, 'search', return_value={'memories': []}):
            core._preparar_toolkit('No project')
        self.assertNotIn('UPDATED_REFERENCE', json.dumps(core.historico))

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
