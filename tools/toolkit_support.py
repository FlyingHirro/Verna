"""Small schema/result helpers shared by the optional toolkit modules."""
import json
import os
from pathlib import Path
from tools.model_config import MODEL, OLLAMA_BASE

DATA_DIR = Path(os.environ.get("VERNA_DATA_DIR", str(Path.home() / ".verna")))


def schema(name, description, properties, required=()):
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": list(required)}}}


def prop(kind="string", description="", **kwargs):
    return {"type": kind, "description": description, **kwargs}


def result(value):
    return json.dumps(value, ensure_ascii=False, default=str, allow_nan=False)


def path_arg(args, key="path"):
    value = args.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} is required")
    return Path(value).expanduser().absolute()
