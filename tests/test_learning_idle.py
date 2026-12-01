"""H13: learning side requests run only when Hiro is idle, never between two messages.

On Strata a side request with a different prompt can evict the cached conversation, so
the next real message would re-read everything. Waiting for idle time moves that cost
to when nobody is waiting.
"""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from App import learning
from tools import conversation_store as chats, workspace_store as store


class LearningWaitsForIdle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for target, name in ((store, 'workspace.db'), (chats, 'chats.db')):
            value = Path(tmp.name) / name if target is store else str(Path(tmp.name) / name)
            patcher = mock.patch.object(target, 'DB_PATH', value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(learning, 'IDLE_SECONDS', 0.6)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_correction_lesson_waits_until_the_user_has_been_idle(self):
        from App.workspace_features import WorkspaceFeatures
        api = WorkspaceFeatures.__new__(WorkspaceFeatures)
        api._window = None
        cid = chats.criar_conversa()
        for role, content in (('user', 'answer'), ('assistant', 'In English.'), ('user', 'No, in Portuguese')):
            chats.adicionar_mensagem(cid, role, content)
        calls, done = [], threading.Event()

        def extract(previous, text):
            calls.append(time.monotonic())
            done.set()
            return None

        with mock.patch.object(learning, 'extract', side_effect=extract):
            learning.note_activity()
            started = time.monotonic()
            api._extract_correction(cid, 'No, in Portuguese')
            time.sleep(0.3)
            learning.note_activity()  # Hiro sends another message: the clock restarts.
            restarted = time.monotonic()
            self.assertTrue(done.wait(5))
        self.assertGreaterEqual(calls[0] - restarted, 0.55)
        self.assertGreater(calls[0] - started, 0.85)


from tests.inference_isolation import isolate_module  # noqa: E402
isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
