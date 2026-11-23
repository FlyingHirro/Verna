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


if __name__ == '__main__':
    unittest.main()


class SuiteIsolationTests(unittest.TestCase):
    def test_suite_does_not_read_the_project_backend_choice(self):
        project = Path(__file__).resolve().parents[1] / 'config/inference.json'
        self.assertNotEqual(inference_backend.config_path(), project.resolve())
