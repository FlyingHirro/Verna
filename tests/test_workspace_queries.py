"""Workspace listings filter and limit in SQL, with indexes, and keep their results."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import workspace_store as store


class WorkspaceQueryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patcher = patch.object(store, 'DB_PATH', Path(folder.name) / 'workspace.db')
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_filters_match_the_python_filters_they_replace(self):
        for index in range(12):
            store.save('task', {'conversation_id': index % 3, 'status': ['running', 'completed', 'queued'][index % 3],
                                'origin': 'cli' if index % 2 else 'desktop', 'ui_request_id': f'r{index}'})
        everything = store.listing('task')
        self.assertEqual(store.listing('task', conversation_id=1), [t for t in everything if t['conversation_id'] == 1])
        statuses = {'running', 'queued'}
        self.assertEqual(store.listing('task', status=statuses), [t for t in everything if t['status'] in statuses])
        self.assertEqual(store.listing('task', origin='cli', conversation_id=2),
                         [t for t in everything if t['origin'] == 'cli' and t['conversation_id'] == 2])
        self.assertEqual(store.listing('task', limit=5), everything[:5])
        self.assertEqual(store.listing('task', limit=5, offset=5), everything[5:10])
        self.assertEqual(store.listing('task', status=set()), [])
        with self.assertRaises(ValueError):
            store.listing('task', objective='x')

    def test_filtered_queries_use_their_index(self):
        store.save('task', {'conversation_id': 1, 'status': 'running'})
        with store.connect() as conn:
            plan = ' '.join(row[3] for row in conn.execute(
                "EXPLAIN QUERY PLAN SELECT data FROM records INDEXED BY records_conversation_id "
                "WHERE kind=? AND json_extract(data,'$.conversation_id') = ? ORDER BY updated DESC", ('task', 1)))
            self.assertIn('records_conversation_id', plan)
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], store.SCHEMA_VERSION)

    def test_version_one_store_is_upgraded_in_place(self):
        path = Path(store.DB_PATH)
        conn = sqlite3.connect(path)
        try:
            conn.execute('CREATE TABLE records(kind TEXT,id TEXT,data TEXT,updated REAL,PRIMARY KEY(kind,id))')
            conn.execute('CREATE TABLE project_chats(conversation_id INTEGER PRIMARY KEY,project_id TEXT)')
            conn.execute("INSERT INTO records VALUES('task','a','{\"id\":\"a\",\"conversation_id\":4}',1)")
            conn.execute('PRAGMA user_version=1')
            conn.commit()
        finally:
            conn.close()
        self.assertEqual([t['id'] for t in store.listing('task', conversation_id=4)], ['a'])

    def test_interrupt_stale_never_overwrites_newer_state(self):
        task = store.save('task', {'conversation_id': 1, 'status': 'running', 'events': []})
        store.event(task['id'], 'note', 'written after the snapshot')
        store.interrupt_stale(skip_live_owners=False)
        current = store.get('task', task['id'])
        self.assertEqual(current['status'], 'interrupted')
        self.assertEqual([e['text'] for e in current['events']], ['written after the snapshot'])


if __name__ == '__main__':
    unittest.main()
