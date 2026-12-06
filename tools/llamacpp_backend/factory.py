"""Owned local runtimes and transactional settings; imports start no processes."""
import atexit
import copy
import json
import os
import threading
import weakref
from pathlib import Path

from .managed_client import ManagedClient
from .runtime_supervisor import RuntimeSupervisor, RuntimeDriver, EmbeddingRuntimeDriver
from . import settings

_lock = threading.RLock()
_manager = _embedding_manager = _config = None
_clients = weakref.WeakSet()


def transport(config):
    if config.get('transport', 'native') != 'native':
        raise ValueError('Only the native llama.cpp transport is supported')
    return 'native'


def configuration_path():
    return settings.config_path(Path(__file__).resolve().parents[2])


def configuration():
    global _config
    with _lock:
        if _config is None:
            path = configuration_path()
            root = Path(__file__).resolve().parents[2]
            legacy = root / '.runtime/llamacpp.json'
            source = path
            if not path.is_file() and path == root / 'config/llamacpp.json' and legacy.is_file():
                source = legacy
            stored = json.loads(source.read_text(encoding='utf-8-sig')) if source.is_file() else {}
            config = settings.migrate(stored)
            transport(config)
            from .model_library import metadata as inspect
            profile = settings.chat_profile(config)
            if profile.get('model'):
                try:
                    profile.update(inspect(profile['model']))
                except (OSError,ValueError,UnicodeError) as exc:
                    # Keep the library/settings usable when a selected file was moved.
                    config['model_metadata_error'] = str(exc)
            if source != path:
                settings.save(path, config)
            _config = config
        return _config


def _new_manager(config):
    return RuntimeSupervisor(RuntimeDriver(config, root=config.get('runtime_logs_root')))


def supervisor():
    global _manager
    with _lock:
        if _manager is None:
            config = configuration()
            _require_runtime(config)
            if not settings.chat_profile(config).get('model'):
                raise ValueError('Escolha e carregue um GGUF em Configurações → Modelo e inferência.')
            _manager = _new_manager(config)
        return _manager


def runtime_loaded():
    """Whether a chat server is already running (never starts one)."""
    with _lock:
        manager = _manager
    if manager is None or manager.current is None:
        return False
    try:
        return bool(manager.driver.alive(manager.current))
    except Exception:
        return False


def create_client(timeout, client_kwargs=None):
    with _lock:
        client = ManagedClient(supervisor(), configuration(), timeout, client_kwargs)
        _clients.add(client)
        return client


def embedding_supervisor():
    global _embedding_manager
    with _lock:
        config = configuration()
        if not config.get('embedding'):
            raise ValueError('Nenhum modelo de embeddings configurado.')
        if _embedding_manager is None:
            _embedding_manager = RuntimeSupervisor(EmbeddingRuntimeDriver(config,
                root=Path(config.get('runtime_logs_root', Path(__file__).resolve().parents[2] / '.runtime/llamacpp-runtimes')) / 'embeddings'))
        return _embedding_manager


def metadata(model=None):
    config = configuration()
    profile = settings.chat_profile(config)
    context = settings.context_window(config)
    return {'thinking_values': profile.get('thinking_values', [False]),
            'thinking_default': profile.get('thinking_default', False),
            'context': context, 'provider': 'llamacpp',
            'draft_tokens': settings.effective_draft(config),
            'model': profile.get('alias', ''), 'model_path': profile.get('model'), 'transport': transport(config),
            'generation': {**settings.GENERATION_DEFAULTS, **config.get('generation', {})}}


def _idle():
    if any(not client.cancelled.is_set() for client in _clients):
        raise RuntimeError('Aguarde a geração terminar antes de alterar o modelo ou suas configurações.')


def backend_required():
    """Windows builds load the GPU backend from a separate DLL; a Linux llama-server
    often has it built in, so there the backend library is optional."""
    return os.name == 'nt'


def _require_runtime(config):
    if not config.get('executable') or (backend_required() and not config.get('backend')):
        if not backend_required():
            raise ValueError('Choose the llama-server executable first: verna --setup --server PATH --model PATH.')
        raise ValueError('Escolha o executável llama-server e o backend de GPU em Configurações → Modelo e inferência → Arquivos e servidor.')


def _same(first, second):
    volatile = ('model_metadata_error',)
    return {k: v for k, v in first.items() if k not in volatile} == {k: v for k, v in second.items() if k not in volatile}


def _commit(candidate, load=True):
    """Validate, then load once and persist. Failure retains the previous configuration.

    load=False persists without starting a server; a running one no longer matches
    the saved settings, so it is stopped and the next message starts the new one.
    """
    global _manager, _embedding_manager, _config
    settings.validate(candidate)
    _idle()
    original = configuration()
    has_model = bool(settings.chat_profile(candidate).get('model'))
    if not settings.chat_profile(original).get('model'):
        _require_runtime(candidate)
    unchanged = _same(candidate, settings.migrate(original))
    if unchanged and has_model and load:
        # Nothing changed: make sure it is running, without a restart.
        with supervisor().lease(settings.context_window(original), settings.effective_draft(original)):
            pass
        return metadata()
    if not has_model or not load:
        if not unchanged:
            settings.save(configuration_path(), candidate)
            if _manager is not None:
                _manager.close()
                _manager = None
            if _embedding_manager is not None and candidate.get('embedding') != original.get('embedding'):
                _embedding_manager.close()
                _embedding_manager = None
            _config = candidate
        return metadata()
    if _manager is not None:
        _manager.close()
        _manager = None
    manager = _new_manager(candidate)
    try:
        with manager.lease(settings.context_window(candidate), settings.effective_draft(candidate)):
            pass
        candidate.pop('model_metadata_error', None)
        settings.save(configuration_path(), candidate)
    except BaseException:
        manager.close()
        raise
    if _embedding_manager is not None:
        _embedding_manager.close()
        _embedding_manager = None
    _manager, _config = manager, candidate
    return metadata()


def select_model(path):
    """Load a GGUF with the saved (universal) settings; kept for the mobile companion."""
    return update_settings({'model': path})


def _snapshot(config):
    """Settings and model capabilities the UI shows for a configuration."""
    profile = settings.chat_profile(config)
    return {'model': profile.get('alias', ''), 'model_path': profile.get('model'),
            'model_layers': profile.get('layers'), 'cpu_threads': os.cpu_count() or 1,
            'context': settings.context_window(config), 'max_context': profile.get('context', 1048576),
            'draft_tokens': config.get('default_draft', 0), 'mtp_layers': profile.get('mtp_layers', 0),
            'runtime': {**settings.RUNTIME_DEFAULTS, **config.get('runtime', {})},
            'generation': {**settings.GENERATION_DEFAULTS, **config.get('generation', {})},
            'projector': config.get('projector', ''), 'draft_model': config.get('draft', ''),
            'executable': config.get('executable', ''), 'backend': config.get('backend', ''),
            'embedding_model': config.get('embedding', {}).get('model', ''),
            'embedding_context': config.get('embedding', {}).get('context', 2048),
            'embedding_port': config.get('embedding', {}).get('port', 18548),
            'port': config['port'], 'config_path': str(configuration_path()),
            'launch': _launch_plan(config)}


def runtime_settings():
    """Small UI snapshot of the saved configuration; no loading or hashing."""
    with _lock:
        config = configuration()
        manager = _manager
        loaded = bool(manager and manager.current and manager.driver.alive(manager.current))
        return {**_snapshot(config), 'loaded': loaded,
                'last_error': (manager.fault if manager else None) or config.get('model_metadata_error')}


def _launch_plan(config):
    """What the next llama-server start will use for the selected model, from saved settings."""
    from .runtime_supervisor import command
    profile = settings.chat_profile(config)
    if not profile.get('model'):
        return None
    runtime = {**settings.RUNTIME_DEFAULTS, **config.get('runtime', {})}
    context = settings.context_window(config)
    draft, draft_off = settings.draft_status(config)
    plan = {'model': profile['model'], 'projector': config.get('projector') or None,
            'context': context, 'context_requested': config.get('default_context', 32768),
            'context_limited': context < config.get('default_context', 32768),
            'draft': draft, 'draft_requested': config.get('default_draft', 0), 'draft_off_reason': draft_off,
            'draft_mode': settings.draft_mode(config, draft) if draft else None,
            'draft_model': config.get('draft') or None,
            'gpu_layers': runtime['gpu_layers'], 'threads': runtime['threads'],
            'batch_size': runtime['batch_size'], 'ubatch_size': runtime['ubatch_size'],
            'flash_attention': runtime['flash_attention'],
            'cache_type_k': runtime['cache_type_k'], 'cache_type_v': runtime['cache_type_v'],
            'inkling2_experts_on_cpu': bool(runtime['inkling2_cpu_non_loop_experts'] and profile.get('architecture') == 'inkling2_loop'),
            'command': None}
    if config.get('executable'):
        configured = copy.deepcopy(config)
        settings.chat_profile(configured).update(runtime_context=context, runtime_draft=draft)
        try:
            plan['command'] = command(configured)
        except (KeyError, ValueError) as exc:
            plan['command_error'] = str(exc)
    return plan


def _companion_projector(model):
    """The vision projector shipped with a GGUF: exact name, or the only mmproj beside it."""
    companions = [model.with_name(model.stem + '-mmproj.gguf')]
    # Prefer exact pairing; never guess between multiple projectors.
    siblings = list(model.parent.glob('*mmproj*.gguf'))
    if len(siblings) == 1:
        companions += siblings
    return next((p for p in companions if p.is_file()), None)


_FIELDS = {'model', 'context', 'draft_tokens', 'runtime', 'generation', 'projector', 'draft_model', 'executable', 'backend',
           'port', 'embedding_model', 'embedding_context', 'embedding_port', 'expected_model'}


def _candidate(changes, digest=True):
    """The configuration these changes produce. digest=False (previews) never hashes files."""
    hash_of = settings.file_hash if digest else (lambda path: None)
    candidate = settings.migrate(configuration())
    if not isinstance(changes, dict) or set(changes) - _FIELDS:
        raise ValueError('Configuração desconhecida.')
    current = settings.chat_profile(candidate).get('model')
    if 'expected_model' in changes and changes['expected_model'] != current:
        raise ValueError('O modelo mudou. Recarregue as configurações antes de aplicar.')
    target = changes.get('model')
    if target and (not current or Path(target).resolve() != Path(current).resolve()):
        from .model_library import profile
        candidate['profiles'] = {'chat': profile(candidate, target, digest)}
        candidate.pop('model_metadata_error', None)
        # Runtime, generation, context and draft settings are universal and carry over.
        # Projector and draft GGUFs only fit the model they were made for, so they follow it;
        # files chosen in these same changes still apply below.
        for key in settings.COMPANION_FIELDS:
            candidate.pop(key, None)
        companion = _companion_projector(Path(target))
        if companion:
            candidate['projector'] = str(companion.resolve())
            candidate['projector_sha256'] = hash_of(companion)
    for key, value in changes.items():
        if key in ('expected_model', 'model', 'embedding_context', 'embedding_port'):
            continue
        elif key == 'embedding_model':
            if not value:
                candidate.pop('embedding', None)
                continue
            path = Path(value).expanduser().resolve(strict=True)
            if str(path) != candidate.get('embedding', {}).get('model'):
                from .model_library import metadata as inspect
                if inspect(path)['kind'] != 'embedding':
                    raise ValueError('Escolha um GGUF de embeddings.')
                candidate.setdefault('embedding', {}).update(model=str(path), alias=path.stem,
                    model_sha256=hash_of(path), legacy_aliases=[])
        elif key in ('runtime', 'generation'):
            defaults = settings.RUNTIME_DEFAULTS if key == 'runtime' else settings.GENERATION_DEFAULTS
            if not isinstance(value, dict) or set(value) - set(defaults):
                raise ValueError('Parâmetro desconhecido em ' + key)
            candidate[key].update(value)
        elif key in ('projector', 'draft_model', 'executable', 'backend'):
            target_key = 'draft' if key == 'draft_model' else key
            if value:
                path = Path(value).expanduser().resolve(strict=True)
                if not path.is_file():
                    raise ValueError('Escolha um arquivo: ' + str(path))
                if target_key in ('projector', 'draft') and path.suffix.lower() != '.gguf':
                    raise ValueError('Escolha um arquivo GGUF.')
                # Choosing the same file again re-pins it: a llama.cpp rebuilt in place has a
                # new digest, and the runtime refuses a file whose digest changed.
                if str(path) != candidate.get(target_key) or (
                        digest and candidate.get(target_key + '_sha256') != hash_of(path)):
                    candidate[target_key], candidate[target_key + '_sha256'] = str(path), hash_of(path)
            elif target_key in ('projector', 'draft') or (target_key == 'backend' and not backend_required()):
                candidate.pop(target_key, None)
                candidate.pop(target_key + '_sha256', None)
            else:
                raise ValueError('O executável e backend não podem ficar vazios.')
        else:
            candidate[{'context': 'default_context', 'draft_tokens': 'default_draft'}.get(key, key)] = value
    if candidate.get('embedding'):
        for key in ('embedding_context', 'embedding_port'):
            if key in changes:
                candidate['embedding'][key.removeprefix('embedding_')] = changes[key]
    return candidate


def update_settings(changes):
    """Apply a model choice and its settings together: one validation, at most one load.

    changes['load'] (default True) starts the server now; False only saves.
    """
    with _lock:
        if not isinstance(changes, dict):
            raise ValueError('Configuração desconhecida.')
        load = changes.get('load', True)
        if type(load) is not bool:
            raise ValueError('load deve ser verdadeiro ou falso.')
        return _commit(_candidate({k: v for k, v in changes.items() if k != 'load'}), load)


def preview_settings(changes):
    """How the model would start with these unsaved changes. Never loads, saves or hashes."""
    with _lock:
        if not isinstance(changes, dict):
            raise ValueError('Configuração desconhecida.')
        candidate = _candidate({k: v for k, v in changes.items() if k not in ('expected_model', 'load')}, digest=False)
        snapshot = _snapshot(candidate)
        try:
            settings.validate(candidate)
            snapshot['error'] = None
        except ValueError as exc:
            snapshot['error'] = str(exc)
        return snapshot


def set_models_directory(directory):
    with _lock:
        path = Path(directory).resolve(strict=True)
        if not path.is_dir():
            raise ValueError('Escolha uma pasta.')
        candidate = copy.deepcopy(configuration())
        candidate['models_directory'] = str(path)
        settings.save(configuration_path(), candidate)
        configuration()['models_directory'] = str(path)


def unload_model():
    global _manager
    with _lock:
        _idle()
        if _manager is not None:
            _manager.close()
            _manager = None
    return {'unloaded': True}


def shutdown():
    global _manager, _embedding_manager
    for client in list(_clients):
        client._client.close()
    with _lock:
        for manager in (_manager, _embedding_manager):
            if manager is not None:
                manager.close()
        _manager = _embedding_manager = None


atexit.register(shutdown)
