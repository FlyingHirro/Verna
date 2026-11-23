"""Old and long original requests remain recoverable without cross-chat leaks."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools import conversation_store as store, conversation_history as history


class ConversationRetrievalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        database = patch.object(store, 'DB_PATH', str(Path(self.temp.name)/'history.sqlite3'))
        database.start()
        self.addCleanup(database.stop)
        self.cid = store.criar_conversa('Long original task')

    def get(self, **args):
        return json.loads(history.run({'action': 'get', 'conversation_id': self.cid, **args}))

    def test_older_than_twenty_messages_is_retrievable_in_order_without_duplicates(self):
        ids = [store.adicionar_mensagem(self.cid, 'user' if index % 2 == 0 else 'assistant',
                                       f'Original saved turn {index}') for index in range(53)]
        pages, before = [], None
        while True:
            page = self.get(limit=20, **({'before_id': before} if before else {}))
            pages.append(page['mensagens'])
            if not page['has_more']:
                self.assertIsNone(page['next_before_id'])
                break
            before = page['next_before_id']
        recovered = [message['id'] for page in reversed(pages) for message in page]
        self.assertEqual(recovered, ids)
        self.assertEqual(len(set(recovered)), 53)
        self.assertEqual(pages[-1][0]['content'], 'Original saved turn 0')

    def test_long_unicode_original_message_recovers_every_character_with_offsets(self):
        content = ('Preserve café ☕ 日本語 and exact whitespace.\n' * 1200) + 'Final sentinel Ω'
        identity = store.adicionar_mensagem(self.cid, 'user', content)
        parts, offset = [], 0
        while True:
            page = self.get(message_id=identity, content_offset=offset, max_chars=317)
            self.assertTrue(page['found'])
            self.assertEqual(len(page['mensagens']), 1)
            message = page['mensagens'][0]
            self.assertEqual(message['content_offset'], offset)
            self.assertEqual(message['total_chars'], len(content))
            self.assertLessEqual(len(message['content']), 317)
            parts.append(message['content'])
            if message['next_content_offset'] is None:
                self.assertFalse(message['content_truncated'])
                break
            offset = message['next_content_offset']
        self.assertEqual(''.join(parts), content)

    def test_message_id_must_belong_to_requested_conversation(self):
        other = store.criar_conversa('Private other chat')
        identity = store.adicionar_mensagem(other, 'user', 'Unrelated private original request')
        result = self.get(message_id=identity)
        self.assertFalse(result['found'])
        self.assertEqual(result['mensagens'], [])
        self.assertNotIn('private original request', json.dumps(result))
        self.assertEqual(json.loads(history.run({'action': 'get', 'conversation_id': other,
                                                'message_id': identity}))['mensagens'][0]['content'],
                         'Unrelated private original request')

    def test_existing_get_response_keys_and_preview_length_are_preserved(self):
        store.adicionar_mensagem(self.cid, 'user', 'x' * 5000)
        result = self.get()
        self.assertTrue({'id', 'titulo', 'atualizado_em', 'mensagens'} <= result.keys())
        message = result['mensagens'][0]
        self.assertTrue({'role', 'content', 'criado_em'} <= message.keys())
        self.assertEqual(len(message['content']), 4000)
        self.assertEqual(message['next_content_offset'], 4000)
        self.assertTrue(message['content_truncated'])

    def test_invalid_pagination_cannot_trigger_ambiguous_or_unbounded_reads(self):
        identity = store.adicionar_mensagem(self.cid, 'user', 'Known text')
        for args in ({'before_id': identity, 'message_id': identity}, {'before_id': 0},
                     {'message_id': True}, {'content_offset': 1}, {'content_offset': -1},
                     {'message_id': identity, 'content_offset': 100}, {'max_chars': 0}, {'max_chars': 12001}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.get(**args)
        ending = self.get(message_id=identity, content_offset=len('Known text'))['mensagens'][0]
        self.assertEqual(ending['content'], '')
        self.assertIsNone(ending['next_content_offset'])

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
