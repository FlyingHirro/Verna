"""Silent mechanical repairs and the relevance gates on injected memory/chat context."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from App.verna_core import MEMORY_MIN_SCORE, VernaCore
from tools import registry
from tools.tool_input_repair import repair


class RepairSilence(unittest.TestCase):
    def test_inferred_language_is_reported_because_it_changes_the_run(self):
        fixed = repair('execute_code', {'code': 'print(1)'}, registry.TOOLS)
        self.assertEqual(fixed.args['language'], 'python')
        self.assertTrue(any('language' in note for note in fixed.notes))
        self.assertFalse(fixed.trivial)

    def test_a_call_with_nothing_to_fix_stays_silent(self):
        fixed = repair('execute_code', {'language': 'python', 'code': 'print(1)'}, registry.TOOLS)
        self.assertEqual(fixed.notes, [])
        self.assertTrue(fixed.trivial)

    def test_real_repairs_still_explain_themselves(self):
        fixed = repair('read_file', {'path': 'x.txt'}, registry.TOOLS)
        self.assertTrue(fixed.notes)
        self.assertFalse(fixed.trivial)


class RetrievalGate(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        override = patch('tools.conversation_store.DB_PATH', Path(temp.name) / 'chats.db')
        override.start()
        self.addCleanup(override.stop)
        self.core = VernaCore(42, persistir=True, confirm=lambda *_: True)

    def prepare(self, texto, memories=None, hits=None, embed=None):
        patches = [patch('tools.memory.search',
                         side_effect=RuntimeError('off') if memories is None else
                         lambda query, limit=5: {'memories': memories, 'model': 'fake'})]
        patches.append(patch('tools.conversation_store.buscar_mensagens',
                             side_effect=RuntimeError('off') if hits is None else
                             lambda *a, **k: hits))
        if embed is not None:
            patches.append(patch('tools.memory._embed', side_effect=embed))
        with patches[0], patches[1]:
            if embed is not None:
                with patch('tools.memory._embed', side_effect=embed):
                    self.core._preparar_toolkit(texto)
            else:
                self.core._preparar_toolkit(texto)
        return {'memory': [m for m in self.core.historico if m.get('_memory_context')],
                'chat': [m for m in self.core.historico if m.get('_cross_chat_context')]}

    def test_distant_memories_never_reach_the_prompt(self):
        blocks = self.prepare('what gpu do I run', memories=[
            {'key': 'cat', 'value': 'Hiro has a cat', 'score': 0.2},
            {'key': 'gpu', 'value': 'Hiro runs Gyro-S 128K', 'score': MEMORY_MIN_SCORE + 0.4}])['memory']
        self.assertEqual(len(blocks), 1)
        self.assertIn('Gyro-S', blocks[0]['content'])
        self.assertNotIn('cat', blocks[0]['content'])

    def test_keyword_hits_without_topic_overlap_are_dropped(self):
        hits = [{'message_id': 5, 'termos_correspondentes': ['launch', 'codename'],
                 'titulo': 'Recipes', 'content': 'The launch codename was Gyro.'}]
        blocks = self.prepare('launch codename again', hits=hits,
                              embed=lambda text, query=False: [1.0, 0.0] if query else [0.0, 1.0])['chat']
        self.assertEqual(blocks, [])

    def test_overlapping_hits_are_kept_once_and_deduplicated(self):
        hits = [{'message_id': 5, 'termos_correspondentes': ['launch', 'codename'],
                 'titulo': 'Launch plan', 'content': 'The launch codename was Gyro.'}]
        embed = lambda text, query=False: [1.0, 0.0]
        self.prepare('launch codename again', hits=hits, embed=embed)
        again = self.prepare('launch codename again', hits=hits, embed=embed)['chat']
        self.assertEqual(len(again), 1)
        self.assertIn('Launch plan', again[0]['content'])

    def test_embeddings_off_leave_the_lexical_rule(self):
        hits = [{'message_id': 9, 'termos_correspondentes': ['launch', 'codename'],
                 'titulo': 'Launch plan', 'content': 'The launch codename was Gyro.'}]
        blocks = self.prepare('launch codename again', hits=hits)['chat']
        self.assertEqual(len(blocks), 1)


from tests.inference_isolation import isolate_module  # noqa: E402  (keeps test calls out of ~/.verna logs)

isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
