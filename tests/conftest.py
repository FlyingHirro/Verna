"""Suite-wide isolation: tests never follow the user's own backend choice."""
import os
import tempfile

# A path that never exists: the dispatcher then uses its defaults (llama.cpp).
os.environ['VERNA_INFERENCE_CONFIG'] = os.path.join(tempfile.mkdtemp(prefix='verna-tests-'), 'inference.json')
