"""Databases that lived beside the code are adopted into the data folder once."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import conversation_store, reminders
from tools.data_location import adopt_legacy_database
from tools.toolkit_support import DATA_DIR


def make_db(path, value):
    conn = sqlite3.connect(path)
    try:
        conn.execute('CREATE TABLE t(v TEXT)')
        conn.execute('INSERT INTO t VALUES(?)', (value,))
        conn.commit()
    finally:
        conn.close()


def read_db(path):
    conn = sqlite3.connect(path)
    try:
        return [row[0] for row in conn.execute('SELECT v FROM t')]
    finally:
        conn.close()


class DataLocationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_legacy_store_is_copied_once_and_kept(self):
        legacy, target = self.root / 'old.db', self.root / 'data' / 'new.db'
        make_db(legacy, 'history')
        self.assertTrue(adopt_legacy_database(legacy, target))
        self.assertEqual(read_db(target), ['history'])
        self.assertTrue(legacy.exists())
        make_db(self.root / 'other.db', 'newer')
        self.assertFalse(adopt_legacy_database(self.root / 'other.db', target))  # Never overwrites.
        self.assertEqual(read_db(target), ['history'])

    def test_missing_legacy_store_starts_fresh(self):
        self.assertFalse(adopt_legacy_database(self.root / 'none.db', self.root / 'new.db'))
        self.assertFalse((self.root / 'new.db').exists())

    def test_stores_default_to_the_data_folder(self):
        self.assertEqual(Path(conversation_store.DEFAULT_DB_PATH), Path(DATA_DIR) / 'conversations.db')
        self.assertEqual(Path(reminders.DEFAULT_DB_PATH), Path(DATA_DIR) / 'reminders.db')

    def test_conversation_store_adopts_its_legacy_file_on_first_use(self):
        legacy, target = self.root / 'conversations.db', self.root / 'data' / 'conversations.db'
        with patch.object(conversation_store, 'LEGACY_DB_PATH', str(legacy)), \
             patch.object(conversation_store, 'DEFAULT_DB_PATH', str(target)), \
             patch.object(conversation_store, 'DB_PATH', str(legacy)):
            first = conversation_store.criar_conversa('kept')
        with patch.object(conversation_store, 'LEGACY_DB_PATH', str(legacy)), \
             patch.object(conversation_store, 'DEFAULT_DB_PATH', str(target)), \
             patch.object(conversation_store, 'DB_PATH', str(target)):
            self.assertTrue(conversation_store.conversa_existe(first))
            self.assertTrue(target.exists())


if __name__ == '__main__':
    unittest.main()
