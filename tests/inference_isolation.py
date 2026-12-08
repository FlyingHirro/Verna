"""Tests never follow the user's own machine state.

Works under ``python -m unittest discover -s tests`` (and pytest): ``isolate_module(globals())``
at the end of a test module wraps the setUp of every TestCase defined there, so each test
points these at files that do not exist, in its own temp folder:

- VERNA_INFERENCE_CONFIG (config/inference.json): the dispatcher uses its defaults (llama.cpp).
  A test that needs Strata sets the variable itself after setUp.
- VERNA_LLAMACPP_CONFIG (config/llamacpp.json), with the factory's cached copy cleared, so the
  user's model, context and generation settings never shape a test's budgets.
- local_host.REGISTRATION (~/.verna/cli-host.json): a Verna terminal running on this PC would
  otherwise make the desktop bridge refuse model changes and route turns to that terminal.
- action_log.DB_PATH and inference_telemetry.DB_PATH: test calls must not appear in the user's
  Action History or inference log. A test that patches them itself still wins (its patch is newer).
"""
import os
import tempfile
import unittest
from unittest.mock import patch


def isolate_inference_config(case):
    from App import local_host
    from tools.llamacpp_backend import factory, settings
    from tools.strata_backend import factory as strata_factory
    from tools import action_log, inference_telemetry
    folder = tempfile.TemporaryDirectory(prefix='verna-tests-')
    case.addCleanup(folder.cleanup)
    # Cleanups run LIFO, so every patcher stops before the folder is removed.
    for patcher in (
            patch.dict(os.environ, {'VERNA_INFERENCE_CONFIG': os.path.join(folder.name, 'inference.json'),
                                    'VERNA_LLAMACPP_CONFIG': os.path.join(folder.name, 'llamacpp.json')}),
            patch.object(factory, '_config', None),
            patch.object(local_host, 'REGISTRATION', local_host.Path(folder.name) / 'cli-host.json'),
            # Remembered runtime facts and file digests live in the data folder.
            patch.object(strata_factory, '_remembered', {}),
            patch.object(strata_factory, '_remembered_path', lambda: local_host.Path(folder.name) / 'strata-runtime.json'),
            patch.object(settings, '_DIGESTS', {}),
            patch.object(settings, '_digest_file', lambda: local_host.Path(folder.name) / 'file-digests.json'),
            # Logs the user reads (Action History, inference telemetry): test calls once filled
            # ~/.verna/actions.sqlite3 with fixture paths the model then saw in action_history.
            patch.object(action_log, 'DB_PATH', local_host.Path(folder.name) / 'actions.sqlite3'),
            patch.object(inference_telemetry, 'DB_PATH', local_host.Path(folder.name) / 'inference-requests.sqlite3')):
        patcher.start()
        case.addCleanup(patcher.stop)


def isolated(cls):
    """Class decorator: isolate the inference config before the class's own setUp runs."""
    if cls.__dict__.get('_inference_isolated'):
        return cls
    original = cls.setUp

    def setUp(self):
        isolate_inference_config(self)
        original(self)

    cls.setUp = setUp
    cls._inference_isolated = True
    return cls


def isolate_module(namespace):
    """Apply ``isolated`` to every TestCase class the calling module defines."""
    for value in list(namespace.values()):
        if (isinstance(value, type) and issubclass(value, unittest.TestCase)
                and value.__module__ == namespace.get('__name__')):
            isolated(value)
