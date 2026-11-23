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

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())
