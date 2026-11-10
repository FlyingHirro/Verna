"""Single model configuration, read at application startup."""
import os

MODEL = os.environ.get('VERNA_MODEL', '').strip() or 'VernaGem2'
VISION_MODEL = os.environ.get('VERNA_VISION_MODEL', '').strip() or MODEL
EMBED_MODEL = os.environ.get('VERNA_EMBED_MODEL', '').strip() or 'EmbeddingGemma2'
OLLAMA_BASE = (os.environ.get('VERNA_OLLAMA_URL', '').strip() or 'http://localhost:11434').rstrip('/')
TOOL_CREATION_TIMEOUT = max(1, float(os.environ.get('VERNA_TOOL_CREATION_TIMEOUT', '9000')))

# Chat, vision, agents and embeddings use independent llama.cpp runtimes.
BACKEND = (os.environ.get("VERNA_BACKEND", "llamacpp").strip() or "llamacpp").lower()
if BACKEND not in {"ollama", "llamacpp"}:
    raise ValueError("VERNA_BACKEND must be ollama or llamacpp")
