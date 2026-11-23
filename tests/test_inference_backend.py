"""Backend selection between llama.cpp and Strata; no processes are started."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from tools import inference_backend, inference_support


class BackendConfigTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'inference.json'
        self.env = patch.dict(os.environ, {'VERNA_INFERENCE_CONFIG': str(self.path)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.directory.cleanup()

    def test_missing_config_defaults_to_llamacpp(self):
        self.assertEqual(inference_backend.name(), 'llamacpp')
        self.assertEqual(inference_backend.load_config()['strata'],
                         {'preset': None, 'cli': None, 'url': None, 'api_key': None})

    def test_unknown_backend_value_falls_back_to_llamacpp(self):
        self.path.write_text(json.dumps({'backend': 'ollama'}), encoding='utf-8')
        self.assertEqual(inference_backend.name(), 'llamacpp')

    def test_save_then_load_roundtrip(self):
        config = inference_backend.load_config()
        config['backend'] = 'strata'
        config['strata']['preset'] = 'Office'
        inference_backend.save_config(config)
        loaded = inference_backend.load_config()
        self.assertEqual(loaded['backend'], 'strata')
        self.assertEqual(loaded['strata']['preset'], 'Office')
        self.assertEqual(inference_backend.name(), 'strata')

    def test_llamacpp_backend_is_the_llamacpp_factory(self):
        from tools.llamacpp_backend import factory
        self.assertIs(inference_backend.active(), factory)


class RoutingTests(unittest.TestCase):
    def test_inference_client_routes_through_dispatcher(self):
        with patch('tools.inference_backend.create_client', return_value=Mock()) as create:
            wrapper = inference_support.inference_client(timeout=5)
            self.assertIs(wrapper.client, create.return_value)

    def test_telemetry_reports_active_backend(self):
        client = MagicMock()
        client.config = {}
        from tools.llamacpp_backend.provider_client import ResponseView
        client.chat.return_value = ResponseView({'message': {'content': 'ok'}, 'done': True})
        recorded = []
        with patch('tools.inference_backend.create_client', return_value=client), \
             patch('tools.inference_backend.name', return_value='strata'), \
             patch('tools.inference_telemetry.record', side_effect=lambda entry: recorded.append(dict(entry))):
            with inference_support.inference_client(timeout=5) as wrapper:
                wrapper.chat(model='x', messages=[])
        self.assertTrue(recorded)
        self.assertTrue(all(entry['backend'] == 'strata' for entry in recorded))



class SuiteIsolationTests(unittest.TestCase):
    def test_suite_does_not_read_the_project_backend_choice(self):
        project = Path(__file__).resolve().parents[1] / 'config/inference.json'
        self.assertNotEqual(inference_backend.config_path(), project.resolve())


class SwitchTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'inference.json'
        self.env = patch.dict(os.environ, {'VERNA_INFERENCE_CONFIG': str(self.path)})
        self.env.start()
        from tools.llamacpp_backend import factory as llama
        from tools.strata_backend import factory as strata
        self.llama, self.strata = llama, strata
        self.patches = [patch.object(llama, '_idle'), patch.object(llama, 'unload_model'),
                        patch.object(strata, 'busy', return_value=False), patch.object(strata, 'unload_model'),
                        patch.object(strata._lifecycle, 'invalidate')]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.env.stop()
        self.directory.cleanup()

    def test_switch_to_strata_unloads_llama_and_saves(self):
        result = inference_backend.switch('strata', 'Office')
        self.assertEqual(result, {'backend': 'strata', 'preset': 'Office'})
        self.llama.unload_model.assert_called_once()
        self.strata.unload_model.assert_not_called()
        self.assertEqual(inference_backend.load_config()['strata']['preset'], 'Office')
        self.assertEqual(inference_backend.name(), 'strata')

    def test_switch_to_llamacpp_stops_only_our_strata(self):
        inference_backend.switch('strata', 'Office')
        self.llama.unload_model.reset_mock()
        inference_backend.switch('llamacpp')
        self.strata.unload_model.assert_called_once()  # stop_if_ours: foreign instances stay up
        self.llama.unload_model.assert_not_called()
        self.assertEqual(inference_backend.load_config()['strata']['preset'], 'Office')  # remembered

    def test_changing_preset_stops_the_previous_one_we_started(self):
        inference_backend.switch('strata', 'Office')
        inference_backend.switch('strata', 'Fast')
        self.strata.unload_model.assert_called_once()
        self.assertEqual(inference_backend.load_config()['strata']['preset'], 'Fast')

    def test_switch_refused_while_generating(self):
        self.strata.busy.return_value = True
        with self.assertRaises(RuntimeError) as caught:
            inference_backend.switch('llamacpp')
        self.assertEqual(str(caught.exception), 'Aguarde a geração terminar antes de trocar o backend.')
        self.llama._idle.side_effect = RuntimeError('busy')
        self.strata.busy.return_value = False
        with self.assertRaises(RuntimeError):
            inference_backend.switch('strata', 'Office')
        self.assertFalse(self.path.exists())

    def test_switch_rejects_unknown_backend(self):
        with self.assertRaises(ValueError):
            inference_backend.switch('ollama')


from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
