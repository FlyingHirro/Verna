"""Tests never follow the user's own backend choice (config/inference.json or VERNA_INFERENCE_CONFIG).

Works under ``python -m unittest discover -s tests`` (and pytest): ``isolate_module(globals())``
at the end of a test module wraps the setUp of every TestCase defined there, so each test
points VERNA_INFERENCE_CONFIG at a file that does not exist, in its own temp folder. The
dispatcher then uses its defaults (llama.cpp). A test that needs Strata sets the variable
itself after setUp.
"""
import os
import tempfile
import unittest
from unittest.mock import patch


def isolate_inference_config(case):
    folder = tempfile.TemporaryDirectory(prefix='verna-tests-')
    case.addCleanup(folder.cleanup)
    patcher = patch.dict(os.environ, {'VERNA_INFERENCE_CONFIG': os.path.join(folder.name, 'inference.json')})
    patcher.start()
    case.addCleanup(patcher.stop)  # Runs before folder.cleanup (cleanups are LIFO).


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
