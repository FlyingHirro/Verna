"""Single model configuration, read at application startup."""
import os

MODEL = os.environ.get('VERNA_MODEL', '').strip() or 'VernaGem2'
VISION_MODEL = os.environ.get('VERNA_VISION_MODEL', '').strip() or MODEL
EMBED_MODEL = os.environ.get('VERNA_EMBED_MODEL', '').strip() or 'EmbeddingGemma'
OLLAMA_BASE = (os.environ.get('VERNA_OLLAMA_URL', '').strip() or 'http://localhost:11434').rstrip('/')
TOOL_CREATION_TIMEOUT = max(1, float(os.environ.get('VERNA_TOOL_CREATION_TIMEOUT', '900')))

# Optional transport; the existing Ollama defaults remain unchanged.
BACKEND = (os.environ.get("VERNA_BACKEND", "ollama").strip() or "ollama").lower()
if BACKEND not in {"ollama", "llamacpp"}:
    raise ValueError("VERNA_BACKEND must be ollama or llamacpp")
