"""Single model configuration, read at application startup."""
import os

MODEL = os.environ.get('VERNA_MODEL', '').strip() or 'local-chat'
VISION_MODEL = os.environ.get('VERNA_VISION_MODEL', '').strip() or MODEL
EMBED_MODEL = os.environ.get('VERNA_EMBED_MODEL', '').strip() or 'local-embeddings'
TOOL_CREATION_TIMEOUT = max(1, float(os.environ.get('VERNA_TOOL_CREATION_TIMEOUT', '9000')))
