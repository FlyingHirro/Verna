import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tools.llamacpp_backend import prompt_cache
from tools.llamacpp_backend.prompt_cache import PromptCache


class FakeServer:
    """Records slot calls; save writes a file like llama-server does."""

    def __init__(self, directory, fail=()):
        self.directory, self.fail, self.calls = Path(directory), set(fail), []

    def post(self, url, json=None, timeout=None):
        action = url.split('action=')[1]
        self.calls.append((action, json['filename']))
        if action in self.fail:
            raise OSError('slot unavailable')
        if action == 'save':
            (self.directory / json['filename']).write_bytes(b'kv')
            time.sleep(0.01)  # distinct mtimes for pruning order
        return mock.Mock(raise_for_status=lambda: None)


def info(conversation, agent='parent'):
    return {'conversation_id': conversation, 'agent_id': agent}


class PromptCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.server = FakeServer(self.tmp.name)
        patcher = mock.patch.object(prompt_cache.httpx, 'post', self.server.post)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cache = PromptCache(self.tmp.name, max_files=4)

    def request(self, conversation, agent='parent', runner=1):
        self.cache.before_request('http://127.0.0.1:1', 'fp', runner, info(conversation, agent), log=lambda *_: None)

    def test_same_conversation_never_touches_disk(self):
        self.request(1)
        self.request(1)
        self.request(1)
        self.assertEqual(self.server.calls, [])

    def test_switch_saves_previous_and_restores_on_return(self):
        self.request(1)
        self.request(2)
        self.request(1)
        self.assertEqual(self.server.calls, [('save', 'fp-1.bin'), ('save', 'fp-2.bin'), ('restore', 'fp-1.bin')])

    def test_unchanged_restored_snapshot_is_not_saved_again(self):
        self.request(1)
        self.request(2)
        self.cache.dirty = False  # simulate: restored conversation 2 had no request yet
        self.request(3)
        self.assertNotIn(('save', 'fp-2.bin'), self.server.calls[1:])

    def test_helpers_borrow_slot_and_parent_is_restored(self):
        self.request(1)
        self.request(1, agent='helper:vision')
        self.request(1, agent='helper:vision')
        self.request(1)
        self.assertEqual(self.server.calls, [('save', 'fp-1.bin'), ('restore', 'fp-1.bin')])

    def test_parallel_agents_keep_their_own_snapshots(self):
        self.request(1)
        self.request(1, agent='a1')
        self.request(1, agent='a2')
        self.request(1, agent='a1')
        self.request(1)
        self.assertEqual(self.server.calls, [
            ('save', 'fp-1.bin'), ('save', 'fp-1~a1.bin'), ('save', 'fp-1~a2.bin'),
            ('restore', 'fp-1~a1.bin'), ('save', 'fp-1~a1.bin'), ('restore', 'fp-1.bin')])

    def test_save_holder_writes_the_slot_owner_before_a_stop(self):
        self.request(1)
        self.assertFalse(self.cache.save_holder('http://127.0.0.1:1', 'fp', runner=2, log=lambda *_: None))
        self.assertTrue(self.cache.save_holder('http://127.0.0.1:1', 'fp', runner=1, log=lambda *_: None))
        self.assertFalse(self.cache.save_holder('http://127.0.0.1:1', 'fp', runner=1, log=lambda *_: None))
        self.assertEqual(self.server.calls, [('save', 'fp-1.bin')])

    def test_agent_snapshots_never_evict_conversations(self):
        self.cache.max_files = 2
        for conversation in (1, 2):
            self.request(conversation)
        for agent in ('a1', 'a2', 'a3'):
            self.request(2, agent=agent)
        self.request(3)
        names = sorted(p.name for p in Path(self.tmp.name).glob('*.bin'))
        self.assertIn('fp-1.bin', names)
        self.assertIn('fp-2.bin', names)
        self.assertEqual(sum('~' in n for n in names), 2)

    def test_forget_also_removes_agent_snapshots(self):
        self.request(1)
        self.request(1, agent='a1')
        self.request(2)
        self.cache.forget(1)
        self.assertEqual(sorted(p.name for p in Path(self.tmp.name).glob('*.bin')), [])

    def test_helper_without_conversation_does_not_snapshot(self):
        self.request(None)
        self.request(None)
        self.assertEqual(self.server.calls, [])

    def test_new_server_process_resets_holder(self):
        self.request(1, runner=1)
        self.request(1, runner=2)  # restarted server: slot is empty, nothing to save
        self.assertEqual(self.server.calls, [('restore', 'fp-1.bin')] if (Path(self.tmp.name) / 'fp-1.bin').exists()
                         else [])

    def test_failed_restore_deletes_bad_snapshot_and_continues(self):
        self.request(1)
        self.request(2)
        self.server.fail = {'restore'}
        self.request(1)
        self.assertFalse((Path(self.tmp.name) / 'fp-1.bin').exists())

    def test_failed_save_never_raises(self):
        self.server.fail = {'save'}
        self.request(1)
        self.request(2)  # would raise if failures propagated

    def test_count_cap_keeps_newest(self):
        for conversation in range(1, 8):
            self.request(conversation)
        names = sorted(p.name for p in Path(self.tmp.name).glob('*.bin'))
        self.assertEqual(len(names), 4)
        self.assertNotIn('fp-1.bin', names)

    def test_byte_cap(self):
        cache = PromptCache(self.tmp.name, max_files=10, max_bytes=3)
        for conversation in range(1, 5):
            cache.before_request('http://x', 'fp', 1, info(conversation), log=lambda *_: None)
        self.assertLessEqual(len(list(Path(self.tmp.name).glob('*.bin'))), 2)

    def test_disabled_does_nothing(self):
        cache = PromptCache(self.tmp.name, max_files=0)
        cache.before_request('http://x', 'fp', 1, info(1), log=lambda *_: None)
        cache.before_request('http://x', 'fp', 1, info(2), log=lambda *_: None)
        self.assertEqual(self.server.calls, [])

    def test_forget_removes_files_for_that_conversation_only(self):
        self.request(1)
        self.request(2)
        self.request(3)
        self.cache.forget(1)
        names = sorted(p.name for p in Path(self.tmp.name).glob('*.bin'))
        self.assertEqual(names, ['fp-2.bin'])

    def test_unsafe_conversation_ids_cannot_escape_directory(self):
        self.assertEqual(PromptCache.key_for(info('../../evil')), '______evil')

    def test_fingerprint_changes_with_kv_layout(self):
        config = {'profiles': {'chat': {'model_sha256': 'abc', 'alias': 'm'}}, 'runtime': {}}
        base = prompt_cache.fingerprint(config, {'context': 32768, 'draft_tokens': 0})
        self.assertNotEqual(base, prompt_cache.fingerprint(config, {'context': 65536, 'draft_tokens': 0}))
        self.assertNotEqual(base, prompt_cache.fingerprint({**config, 'runtime': {'cache_type_k': 'q8_0'}},
                                                           {'context': 32768, 'draft_tokens': 0}))


class ManagedClientHookTests(unittest.TestCase):
    def test_conversation_info_is_found_through_nested_scopes(self):
        # Regression: MeasuredClient wraps the request in a child scope without info.
        from tools import execution_control as execution
        from tools.llamacpp_backend.managed_client import ManagedClient
        client = ManagedClient(None, {'profiles': {'chat': {'alias': 'm'}}, 'runtime': {}}, 10)
        turn = execution.ExecutionControl()
        turn.info = {'conversation_id': 42, 'agent_id': 'parent'}
        tracker = mock.Mock()
        with mock.patch('tools.llamacpp_backend.prompt_cache.shared', return_value=tracker), \
                execution.scope(turn), execution.scope(execution.ExecutionControl(parent=turn)):
            client._swap_prompt_snapshot({'url': 'http://x', 'runner_pid': 7, 'context': 1, 'draft_tokens': 0})
        self.assertEqual(tracker.before_request.call_args.args[2:], (7, turn.info))


class LaunchAndSettingsTests(unittest.TestCase):
    def config(self, **runtime):
        return {'host': '127.0.0.1', 'port': 1, 'executable': 'llama-server.exe',
                'profiles': {'chat': {'model': 'm.gguf', 'alias': 'm'}}, 'runtime': runtime}

    def test_slot_save_path_only_when_enabled(self):
        from tools.llamacpp_backend.runtime_supervisor import command
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(prompt_cache, 'SNAPSHOT_DIR', Path(tmp) / 's'):
            self.assertIn('--slot-save-path', command(self.config()))
            self.assertNotIn('--slot-save-path', command(self.config(prompt_snapshots=0)))

    def test_setting_is_validated(self):
        from tools.llamacpp_backend import settings
        valid = {**self.config(), 'port': 18547, 'default_context': 32768, 'default_draft': 0}
        settings.validate(valid)  # sanity: the base config passes
        with self.assertRaisesRegex(ValueError, 'Snapshots de conversa'):
            settings.validate({**valid, 'runtime': {'prompt_snapshots': 99}})


import importlib.util

_HAS_WEBVIEW = importlib.util.find_spec('webview') is not None

class WarmupTests(unittest.TestCase):
    def test_warmup_sends_one_token_request_and_restores_history(self):
        from App.verna_core import VernaCore
        core = VernaCore(None, persistir=False)
        before = list(core.historico)
        captured = {}

        class Client:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def chat(self, **kwargs): captured.update(kwargs)

        with mock.patch('App.verna_core.inference_client', return_value=Client()):
            self.assertTrue(core.aquecer_prefixo())
        self.assertEqual(captured['options']['num_predict'], 1)
        self.assertFalse(captured['stream'])
        self.assertEqual(captured['messages'][-1], {'role': 'user', 'content': '.'})
        self.assertEqual(captured['messages'][0]['role'], 'system')
        self.assertTrue(captured['tools'])
        self.assertEqual(core.historico, before)

    def bridge(self):
        from App.verna_ui_bridge import Api
        api = Api.__new__(Api)
        api._envio_lock = threading.Lock()
        api.nivel_thinking_atual = 'ligado'
        return api

    def run_warmup(self, api):
        threads = []
        real = threading.Thread

        def spy(*a, **k):
            t = real(*a, **k)
            threads.append(t)
            return t
        with mock.patch('App.verna_ui_bridge.threading.Thread', side_effect=spy):
            api.aquecer_prefixo_em_segundo_plano()
        for t in threads:
            t.join(15)

    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_bridge_never_loads_a_model_for_warmup(self):
        api = self.bridge()
        with mock.patch('tools.inference_backend.runtime_loaded', return_value=False), \
                mock.patch('App.engine.VernaCore') as core:
            self.run_warmup(api)
        core.assert_not_called()

    @unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
    def test_bridge_warms_when_model_loaded_and_idle(self):
        api = self.bridge()
        with mock.patch('tools.inference_backend.runtime_loaded', return_value=True), \
                mock.patch('App.engine.VernaCore') as core:
            self.run_warmup(api)
        core.return_value.aquecer_prefixo.assert_called_once()
        self.assertFalse(api._envio_lock.locked())

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
