"""Which local server answers chat: llama.cpp (Verna-managed) or Strata (preset-managed).

The choice lives in config/inference.json; a missing file means llama.cpp, so existing
installs behave exactly as before. Embeddings always stay on llama.cpp.
"""
import copy
import importlib
import json
import os
import sys
from pathlib import Path

BACKENDS = ('llamacpp', 'strata')
_MODULES = {'llamacpp': 'tools.llamacpp_backend.factory', 'strata': 'tools.strata_backend.factory'}
DEFAULTS = {'backend': 'llamacpp', 'strata': {'preset': None, 'cli': None, 'url': None, 'api_key': None}}


def config_path():
    override = os.environ.get('VERNA_INFERENCE_CONFIG', '').strip()
    if override:
        return Path(override).expanduser().resolve()
    return Path(__file__).resolve().parents[1] / 'config/inference.json'


def load_config():
    config = copy.deepcopy(DEFAULTS)
    path = config_path()
    try:
        stored = json.loads(path.read_text(encoding='utf-8-sig')) if path.is_file() else {}
    except (OSError, ValueError):
        stored = {}
    if not isinstance(stored, dict):
        stored = {}
    if stored.get('backend') in BACKENDS:
        config['backend'] = stored['backend']
    strata = stored.get('strata')
    if isinstance(strata, dict):
        for key in config['strata']:
            value = strata.get(key)
            if isinstance(value, str) and value.strip():
                config['strata'][key] = value.strip()
    return config


def save_config(config):
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding='utf-8')
    if os.name != 'nt':
        temporary.chmod(0o600)  # It can hold a Strata API key.
    temporary.replace(path)


def name():
    return load_config()['backend']


def module(backend):
    return importlib.import_module(_MODULES[backend])


def active():
    return module(name())


def create_client(timeout, client_kwargs=None):
    return active().create_client(timeout, client_kwargs)


def metadata(model=None):
    return active().metadata(model)


def runtime_loaded():
    return active().runtime_loaded()


def runtime_settings():
    return active().runtime_settings()


def unload_model():
    return active().unload_model()


def shutdown():
    """Stop what Verna owns on both backends; never imports a backend just to stop it."""
    errors = []
    for backend in BACKENDS:
        loaded = sys.modules.get(_MODULES[backend])
        if loaded is None:
            continue
        try:
            loaded.shutdown()
        except Exception as exc:  # One backend failing to stop must not keep the other running.
            errors.append(exc)
    if errors:
        raise errors[0]


BUSY = 'Aguarde a geração terminar antes de trocar o backend.'


def switch(backend, preset=None):
    """Make `backend` the chat backend, releasing the other one first (one model on the GPU).

    `preset` picks the Strata preset; None keeps the saved one. Switching away from Strata
    stops only an instance Verna started; one started from the Strata app keeps running.
    """
    if backend not in BACKENDS:
        raise ValueError(f'Backend desconhecido: {backend}')
    llama, strata = module('llamacpp'), module('strata')
    try:
        llama._idle()
    except RuntimeError as exc:
        raise RuntimeError(BUSY) from exc
    if strata.busy():
        raise RuntimeError(BUSY)
    config = load_config()
    previous, previous_preset = config['backend'], config['strata']['preset']
    if preset is not None:
        config['strata']['preset'] = preset.strip() or None
    if backend == 'strata':
        llama.unload_model()
        if previous == 'strata' and config['strata']['preset'] != previous_preset:
            strata.unload_model()
    elif previous == 'strata':
        strata.unload_model()
    config['backend'] = backend
    save_config(config)
    strata._lifecycle.invalidate()
    return {'backend': backend, 'preset': config['strata']['preset']}
