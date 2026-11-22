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


if __name__ == '__main__':
    unittest.main()
