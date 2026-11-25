"""Event streams wake only their own clients; the phone token leaves the synced folder."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from App import local_host
from App.mobile_server import MobileServer, _Tail


class HostStreamTests(unittest.TestCase):
    def test_events_after_slices_the_contiguous_backlog(self):
        host = Mock(lock=threading.RLock())
        client = local_host.Client(host, 'C:\\', None)
        for index in range(local_host.EVENT_BACKLOG + 10):  # The oldest ten fall out.
            client.seq += 1
            client.events.append({'seq': client.seq})
        events = local_host.LocalHost._events_after(client, client.seq - 3)
        self.assertEqual([e['seq'] for e in events], [client.seq - 2, client.seq - 1, client.seq])
        self.assertEqual(local_host.LocalHost._events_after(client, client.seq), [])
        oldest = local_host.LocalHost._events_after(client, 0)
        self.assertEqual(oldest[0]['seq'], 11)
        self.assertEqual(len(oldest), local_host.EVENT_BACKLOG)

    def test_a_delivered_event_wakes_its_client_stream(self):
        host = local_host.LocalHost.__new__(local_host.LocalHost)
        host.lock = threading.RLock()
        host.condition = threading.Condition(host.lock)
        client = local_host.Client(host, 'C:\\', 1)
        woke = threading.Event()

        def wait():
            with host.condition:
                if client.wakeup.wait(5):
                    woke.set()
        waiter = threading.Thread(target=wait)
        waiter.start()
        threading.Event().wait(.1)
        host.deliver(client, 'text', {'conversation_id': 1})
        waiter.join(5)
        self.assertTrue(woke.is_set())


class MobileTokenTests(unittest.TestCase):
    def test_saved_token_moves_to_the_data_folder_and_stays_paired(self):
        with tempfile.TemporaryDirectory() as folder:
            legacy = Path(folder) / '.runtime' / 'mobile.json'
            legacy.parent.mkdir()
            token = 'x' * 43
            legacy.write_text(json.dumps({'token': token}), encoding='utf-8')
            with patch('tools.toolkit_support.DATA_DIR', Path(folder) / 'data'):
                server = MobileServer(Mock())
            server.legacy_path = legacy
            with patch.object(server, '_serve', create=True), \
                 patch('App.mobile_server.ThreadingHTTPServer', side_effect=OSError('no bind in tests'), create=True):
                try:
                    server.start()
                except OSError:
                    pass
            self.assertEqual(server.token, token)
            self.assertFalse(legacy.exists())
            self.assertEqual(json.loads(server.path.read_text(encoding='utf-8'))['token'], token)
            self.assertTrue(str(server.path).startswith(str(Path(folder) / 'data')))

    def test_tail_keeps_the_last_characters(self):
        tail = _Tail(10)
        for piece in ('abc', 'defgh', 'ijklmnop', 'qrstuvwxyz' * 3):
            tail.add(piece)
        self.assertEqual(tail.value(), 'qrstuvwxyz')
        tail.clear()
        self.assertEqual(tail.value(), '')


if __name__ == '__main__':
    unittest.main()
