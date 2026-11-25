"""The managed runtime is reused: no restarts for per-request options, no re-hashing."""
import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from tools.llamacpp_backend import settings
from tools.llamacpp_backend.managed_client import ManagedClient


class FakeSupervisor:
    def __init__(self):
        self.keys = []

    @contextmanager
    def lease(self, context, draft, check=lambda: None):
        self.keys.append((context, draft))
        raise RuntimeError('stop before any HTTP request')
        yield


class RuntimeReuseTests(unittest.TestCase):
    def test_per_request_draft_override_keeps_the_running_server(self):
        supervisor = FakeSupervisor()
        config = {'default_context': 32768, 'default_draft': 3,
                  'profiles': {'chat': {'alias': 'fixture', 'model': 'fixture.gguf', 'mtp_layers': 1}}}
        client = ManagedClient(supervisor, config, 5)
        for options in ({'draft_num_predict': 0}, {}):
            with self.assertRaises(RuntimeError):
                client.chat(model='fixture', messages=[], options=options)
        expected = settings.effective_draft(config)
        self.assertGreater(expected, 0)
        self.assertEqual(supervisor.keys, [(32768, expected), (32768, expected)])

    def test_unchanged_file_digest_is_reused_and_a_change_is_detected(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(settings, '_DIGESTS', {}), \
                patch.object(settings, '_digest_file', return_value=Path(folder) / 'digests.json'):
            path = Path(folder) / 'model.gguf'
            path.write_bytes(b'a' * 1000)
            first = settings.file_hash(path)
            stat = path.stat()
            # Same size and timestamp: the remembered digest stands (as before, per driver).
            path.write_bytes(b'b' * 1000)
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            self.assertEqual(settings.file_hash(path), first)
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000))
            self.assertNotEqual(settings.file_hash(path), first)


from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
