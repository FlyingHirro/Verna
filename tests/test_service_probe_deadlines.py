"""Dependency startup regression tests."""
import tempfile
import unittest
from unittest.mock import Mock, patch
import httpx
from App import runtime_services

class StartupTests(unittest.TestCase):
    def test_health_probe_handles_timeout_and_invalid_payload(self):
        for value in (httpx.ReadTimeout('fixture'), ValueError('invalid JSON')):
            with patch.object(runtime_services.httpx, 'get', side_effect=value):
                self.assertFalse(runtime_services.RuntimeServices._ollama_ready())

    def test_health_probe_accepts_installed_server(self):
        response = Mock()
        response.json.return_value = {'version':'fixture'}
        with patch.object(runtime_services.httpx, 'get', return_value=response):
            self.assertTrue(runtime_services.RuntimeServices._ollama_ready())

    def test_startup_only_launches_local_model_dependency(self):
        with tempfile.TemporaryDirectory() as root, patch.object(runtime_services, 'BACKEND', 'ollama'), patch.object(runtime_services, 'OLLAMA_BASE', 'http://127.0.0.1:11434'), patch.object(runtime_services.RuntimeServices, '_ollama_ready', side_effect=[False,True]), patch.object(runtime_services.RuntimeServices, '_ollama_executable', return_value='ollama'), patch.object(runtime_services.subprocess, 'Popen') as launch:
            services = runtime_services.RuntimeServices(root)
            services._run()
            self.assertEqual(set(services.status()), {'ollama'})
            self.assertEqual(services.status()['ollama']['state'], 'ready')
            launch.assert_called_once()
            self.assertEqual(launch.call_args.args[0], ['ollama','serve'])
            services.stop()
            launch.return_value.kill.assert_not_called()

    def test_llamacpp_startup_validates_chat_and_vision_and_reports_backend(self):
        with patch.object(runtime_services, 'BACKEND', 'llamacpp'), \
             patch.object(runtime_services.RuntimeServices, '_ensure_ollama') as ollama, \
             patch('tools.llamacpp_backend.factory.configuration',return_value={'embedding':{'alias':'encoder'}}), \
             patch('tools.llamacpp_backend.factory.metadata') as metadata:
            services = runtime_services.RuntimeServices()
            services._run()
            self.assertEqual(services.status()['llamacpp']['state'], 'configured')
            self.assertEqual(metadata.call_count, 2)
            ollama.assert_not_called()
            self.assertEqual(set(services.status()), {'llamacpp'})

    def test_llamacpp_configuration_error_is_reported(self):
        with patch.object(runtime_services, 'BACKEND', 'llamacpp'), \
             patch.object(runtime_services.RuntimeServices, '_ensure_ollama'), \
             patch('tools.llamacpp_backend.factory.metadata', side_effect=ValueError('Unknown model')):
            services = runtime_services.RuntimeServices()
            services._run()
            self.assertEqual(services.status()['llamacpp'], {'state':'error','detail':'Unknown model'})
