"""Dependency startup regression tests."""
import unittest
from unittest.mock import patch
from App import runtime_services

class StartupTests(unittest.TestCase):
    def test_llamacpp_startup_validates_chat_and_vision_and_reports_backend(self):
        with patch('tools.llamacpp_backend.factory.configuration',return_value={'embedding':{'alias':'encoder'}}), \
             patch('tools.llamacpp_backend.factory.metadata') as metadata:
            services = runtime_services.RuntimeServices()
            services._run()
            self.assertEqual(services.status()['llamacpp']['state'], 'configured')
            self.assertEqual(metadata.call_count, 2)
            self.assertEqual(set(services.status()), {'llamacpp'})

    def test_llamacpp_configuration_error_is_reported(self):
        with patch('tools.llamacpp_backend.factory.metadata', side_effect=ValueError('Unknown model')):
            services = runtime_services.RuntimeServices()
            services._run()
            self.assertEqual(services.status()['llamacpp'], {'state':'error','detail':'Unknown model'})

    def test_strata_backend_reports_its_preset(self):
        config = {'backend': 'strata', 'strata': {'preset': 'Office', 'cli': None, 'url': None, 'api_key': None}}
        with patch('tools.inference_backend.load_config', return_value=config), \
             patch('tools.llamacpp_backend.factory.configuration', return_value={}), \
             patch('tools.llamacpp_backend.factory.metadata'):
            services = runtime_services.RuntimeServices()
            services._run()
        status = services.status()['strata']
        self.assertEqual(status['state'], 'configured')
        self.assertIn('Office', status['detail'])

    def test_strata_without_preset_or_address_is_pending(self):
        config = {'backend': 'strata', 'strata': {'preset': None, 'cli': None, 'url': None, 'api_key': None}}
        with patch('tools.inference_backend.load_config', return_value=config), \
             patch('tools.llamacpp_backend.factory.configuration', return_value={}), \
             patch('tools.llamacpp_backend.factory.metadata'):
            services = runtime_services.RuntimeServices()
            services._run()
        self.assertEqual(services.status()['strata']['state'], 'pending')

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
