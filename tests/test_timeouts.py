import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import model_config, workspace_store


class TimeoutSettingsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        for patcher in (mock.patch.object(workspace_store, 'DB_PATH', Path(tmp.name) / 'w.db'),
                        mock.patch.object(model_config, '_saved', None),
                        mock.patch.dict('os.environ')):
            patcher.start(); self.addCleanup(patcher.stop)
        import os
        for variable, _ in model_config.TIMEOUTS.values():
            os.environ.pop(variable, None)  # Restored by the patched environ on cleanup.

    def test_defaults_when_nothing_saved(self):
        settings = model_config.timeout_settings()
        for key, (_, default) in model_config.TIMEOUTS.items():
            self.assertEqual((settings[key]['seconds'], settings[key]['source']), (default, 'default'))

    def test_saved_value_applies_without_restart_and_env_wins(self):
        model_config.save_timeouts({'chat': 5000, 'task': 4000})
        self.assertEqual(model_config.timeout('chat'), 5000)
        with mock.patch.dict('os.environ', {'VERNA_CHAT_TIMEOUT': '60'}):
            self.assertEqual(model_config.timeout_settings()['chat'], {'seconds': 60, 'source': 'env',
                             'variable': 'VERNA_CHAT_TIMEOUT', 'default': model_config.TIMEOUTS['chat'][1]})
        model_config._saved = None  # Reread from the store, as after a restart.
        self.assertEqual(model_config.timeout('task'), 4000)

    def test_invalid_values_are_refused(self):
        for bad in ({'chat': 0}, {'chat': True}, {'chat': '60'}, {'other': 60}):
            with self.assertRaises(ValueError):
                model_config.save_timeouts(bad)
        self.assertEqual(model_config.timeout('chat'), model_config.TIMEOUTS['chat'][1])

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
