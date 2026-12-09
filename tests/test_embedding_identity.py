"""Changing the selected encoder must not compare incompatible vector spaces."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from tools import memory


class EmbeddingIdentityTests(unittest.TestCase):
    def test_vectors_follow_encoder_hash_and_reindex_after_a_switch(self):
        with tempfile.TemporaryDirectory() as d,patch.object(memory,'DB_PATH',Path(d)/'memory.db'), \
             patch.object(memory,'_embed',return_value=[1.,0.]), \
             patch('tools.llamacpp_backend.factory.configuration') as config:
            config.return_value={'embedding':{'alias':'same-name','model_sha256':'old-hash'}}
            memory.run({'action':'set','key':'alpha','value':'fixture'})
            self.assertEqual(memory.search('unrelated')['memories'][0]['score'],1.)
            config.return_value={'embedding':{'alias':'same-name','model_sha256':'new-hash','legacy_aliases':[]}}
            self.assertEqual(memory.search('unrelated')['memories'],[])
            self.assertEqual(json.loads(memory.run({'action':'reindex'}))['indexed'],1)
            self.assertEqual(memory.search('unrelated')['memories'][0]['score'],1.)

    def test_legacy_vectors_remain_searchable_only_for_the_migrated_encoder(self):
        with tempfile.TemporaryDirectory() as d,patch.object(memory,'DB_PATH',Path(d)/'memory.db'), \
             patch.object(memory,'_embed',return_value=[1.,0.]), \
             patch('tools.llamacpp_backend.factory.configuration') as config:
            with memory._connect() as db:
                db.execute('INSERT INTO memories VALUES (?,?,?,?,?)',('alpha','fixture','[1,0]','old-alias',0))
            config.return_value={'embedding':{'model_sha256':'old-hash','legacy_aliases':['old-alias']}}
            self.assertEqual(len(memory.search('unrelated')['memories']),1)
            config.return_value={'embedding':{'model_sha256':'new-hash','legacy_aliases':[]}}
            self.assertEqual(memory.search('unrelated')['memories'],[])

class KeywordOnlyMemoryTests(unittest.TestCase):
    """Without llama.cpp, memory runs keyword-only and never attempts (and logs) a failing embed."""

    def test_unconfigured_llamacpp_skips_embedding_and_says_keyword_only(self):
        with tempfile.TemporaryDirectory() as d,patch.object(memory,'DB_PATH',Path(d)/'memory.db'), \
             patch.object(memory,'_retry_after',0), \
             patch('tools.llamacpp_backend.factory.configuration',return_value={'embedding':{'alias':'e'}}), \
             patch('tools.llamacpp_backend.factory.backend_required',return_value=False), \
             patch.object(memory,'inference_client',side_effect=AssertionError('must not try to embed')):
            self.assertFalse(memory.embeddings_available())
            self.assertEqual(memory.mode(),'keyword only')
            saved=json.loads(memory.run({'action':'set','key':'editor','value':'uses helix'}))
            self.assertFalse(saved['indexed'])
            self.assertIn('keyword only',saved['note'])
            found=memory.search('helix editor')
            self.assertEqual((found['mode'],found['memories'][0]['key']),('lexical','editor'))

    def test_configured_llamacpp_counts_as_semantic(self):
        with patch('tools.llamacpp_backend.factory.configuration',
                   return_value={'executable':'/bin/llama-server','embedding':{'alias':'e'}}), \
             patch('tools.llamacpp_backend.factory.backend_required',return_value=False):
            self.assertTrue(memory.embeddings_available())
            self.assertEqual(memory.mode(),'semantic')


from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())
