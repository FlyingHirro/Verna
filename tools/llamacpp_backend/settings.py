"""Validated application settings, independent of process logs and model names."""
import copy
import hashlib
import json
import math
import os
from pathlib import Path

RUNTIME_DEFAULTS = {'gpu_layers': 'auto', 'threads': 0, 'batch_size': 1024,
                    'ubatch_size': 1024, 'flash_attention': 'auto',
                    'cache_type_k': 'f16', 'cache_type_v': 'f16', 'draft_mode': 'auto',
                    'inkling2_cpu_non_loop_experts': False,
                    # Conversation KV snapshots kept on disk (0 disables); see prompt_cache.py.
                    'prompt_snapshots': 4}
GENERATION_DEFAULTS = {'temperature': .7, 'top_k': 40, 'top_p': .9, 'min_p': 0.,
                       'repeat_penalty': 1.12, 'repeat_last_n': 128, 'num_predict': 4096,
                       'thinking_budget': -1}
MODEL_FIELDS = ('default_context', 'default_draft', 'runtime', 'generation', 'projector',
                'projector_sha256', 'draft', 'draft_sha256')


def chat_profile(config):
    # Read legacy files once; new saves use a model-independent name.
    profiles = config.get('profiles', {})
    return profiles.get('chat', profiles.get('production_v5', {}))


def context_window(config):
    return min(config.get('default_context', 32768), chat_profile(config).get('context', 1048576))


def config_path(root):
    override = os.environ.get('VERNA_LLAMACPP_CONFIG', '').strip()
    return Path(override).expanduser().resolve() if override else Path(root) / 'config/llamacpp.json'


def save(path, config):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    try:
        temporary.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding='utf-8')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def migrate(config):
    result = copy.deepcopy(config)
    result['schema_version'] = 2
    result['profiles'] = {'chat': copy.deepcopy(chat_profile(config))}
    for key in ('production_switched', 'native_validation_complete', 'feature_smoke_verified',
                'production_approved', 'standalone'):
        result.pop(key, None)
    for key in ('selected', 'path', 'experimental'):
        result['profiles']['chat'].pop(key, None)
    result['runtime'] = {**RUNTIME_DEFAULTS, **result.get('runtime', {})}
    result['generation'] = {**GENERATION_DEFAULTS, **result.get('generation', {})}
    result.setdefault('default_context', 32768)
    result.setdefault('default_draft', 0)
    result.setdefault('host', '127.0.0.1')
    result.setdefault('port', 18547)
    if result.get('embedding'):
        result['embedding'].setdefault('context',2048)
        result['embedding'].setdefault('port',18548)
        result['embedding'].setdefault('legacy_aliases',[result['embedding'].get('alias')])
    return result


def file_hash(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def draft_mode(config, tokens=None):
    tokens = config.get('default_draft', 0) if tokens is None else tokens
    if type(tokens) is not int or not 0 <= tokens <= 16:
        raise ValueError('Tokens de draft devem ser um inteiro entre 0 e 16.')
    if not tokens:
        return 'none'
    mode = config.get('runtime', {}).get('draft_mode', 'auto')
    if mode == 'auto':
        if config.get('draft'):
            mode = 'mtp' if chat_profile(config).get('architecture', '').startswith('gemma4') else 'draft'
        elif chat_profile(config).get('mtp_layers', 0) > 0:
            mode = 'mtp'
        else:
            raise ValueError('Este GGUF não contém MTP. Selecione um modelo draft compatível ou use 0 tokens de draft.')
    if mode == 'draft' and not config.get('draft'):
        raise ValueError('Selecione o arquivo GGUF do modelo draft para usar draft separado.')
    if mode == 'mtp' and not config.get('draft') and not chat_profile(config).get('mtp_layers', 0):
        raise ValueError('MTP requer camadas MTP no GGUF ou um assistente MTP compatível separado.')
    if mode not in ('mtp', 'draft', 'none'):
        raise ValueError('Modo de draft inválido.')
    if mode == 'none':
        raise ValueError('Para desativar o draft, use 0 tokens.')
    return mode


def validate(config):
    if config.get('host') != '127.0.0.1':
        raise ValueError('O servidor local deve usar 127.0.0.1.')
    for key in ('port',):
        if type(config.get(key)) is not int or not 1024 <= config[key] <= 65535:
            raise ValueError('Porta do llama.cpp deve estar entre 1024 e 65535.')
    context = config.get('default_context')
    maximum = min(chat_profile(config).get('context', 1048576), 1048576)
    if type(context) is not int or not 512 <= context <= maximum:
        raise ValueError(f'Contexto deve estar entre 512 e {maximum} tokens para este modelo.')
    r = {**RUNTIME_DEFAULTS, **config.get('runtime', {})}
    for key, low, high in [('threads', 0, 1024), ('batch_size', 32, 8192), ('ubatch_size', 32, 8192)]:
        if type(r[key]) is not int or not low <= r[key] <= high:
            raise ValueError(f'{key} deve ser um inteiro entre {low} e {high}.')
    if r['ubatch_size'] > r['batch_size']:
        raise ValueError('Microbatch não pode ser maior que o batch.')
    if type(r['prompt_snapshots']) is not int or not 0 <= r['prompt_snapshots'] <= 16:
        raise ValueError('Snapshots de conversa: use um inteiro entre 0 e 16.')
    if type(r['inkling2_cpu_non_loop_experts']) is not bool:
        raise ValueError('A opção de offload dos especialistas do Inkling 2 deve ser booleana.')
    if r['gpu_layers'] not in ('auto', 'all') and (type(r['gpu_layers']) is not int or not 0 <= r['gpu_layers'] <= 1000):
        raise ValueError('Camadas na GPU: use auto, all ou um inteiro entre 0 e 1000.')
    if r['inkling2_cpu_non_loop_experts'] and (
        chat_profile(config).get('architecture') != 'inkling2_loop'
        or (r['gpu_layers'] != 'all' and (type(r['gpu_layers']) is not int or r['gpu_layers'] < 48))
    ):
        raise ValueError('O offload dos especialistas requer Inkling 2 com todas as camadas repetidas na GPU.')
    if r['flash_attention'] not in ('auto', 'on', 'off'):
        raise ValueError('Flash Attention inválida.')
    for key in ('cache_type_k', 'cache_type_v'):
        if r[key] not in ('f32', 'f16', 'bf16', 'q8_0', 'q4_0', 'q4_1', 'iq4_nl', 'q5_0', 'q5_1'):
            raise ValueError('Tipo de cache KV inválido.')
    if r['draft_mode'] not in ('auto', 'mtp', 'draft'):
        raise ValueError('Modo de draft inválido.')
    tokens = config.get('default_draft', 0)
    if type(tokens) is not int or not 0 <= tokens <= 16:
        raise ValueError('Tokens de draft devem ser um inteiro entre 0 e 16.')
    if chat_profile(config).get('model'):
        draft_mode(config)
    embedding = config.get('embedding')
    if embedding:
        if type(embedding.get('port')) is not int or not 1024 <= embedding['port'] <= 65535 or embedding['port'] == config['port']:
            raise ValueError('Use uma porta de embeddings entre 1024 e 65535, diferente da porta do chat.')
        if type(embedding.get('context',2048)) is not int or not 512 <= embedding.get('context',2048) <= 32768:
            raise ValueError('Contexto de embeddings deve estar entre 512 e 32768.')
    g = {**GENERATION_DEFAULTS, **config.get('generation', {})}
    if type(g['thinking_budget']) is not int or not -1 <= g['thinking_budget'] <= 131072:
        raise ValueError('Limite de pensamento deve ser -1 (automático) ou um inteiro entre 0 e 131072.')
    for key, low, high in [('temperature', 0, 2), ('top_p', 0, 1), ('min_p', 0, 1), ('repeat_penalty', 0, 2),
                            ('top_k', 0, 1000), ('repeat_last_n', 0, 1048576), ('num_predict', 64, 131072)]:
        value = g[key]
        if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
            raise ValueError(f'{key} deve estar entre {low} e {high}.')
        if key in ('top_k', 'repeat_last_n', 'num_predict') and type(value) is not int:
            raise ValueError(f'{key} deve ser inteiro.')
    return config


def remember_model(config):
    path = chat_profile(config).get('model')
    if path:
        config.setdefault('model_settings', {})[str(Path(path).resolve())] = {
            **{key: copy.deepcopy(config[key]) for key in MODEL_FIELDS if key in config},
            '_model_sha256': chat_profile(config).get('model_sha256')}


def restore_model(config, profile):
    saved = config.get('model_settings', {}).get(str(Path(profile['model']).resolve()))
    if saved and saved.get('_model_sha256') != profile.get('model_sha256'):
        saved = None
    for key in MODEL_FIELDS:
        config.pop(key, None)
    config.update(default_context=min(profile['context'], 32768), default_draft=0,
                  runtime=copy.deepcopy(RUNTIME_DEFAULTS), generation=copy.deepcopy(GENERATION_DEFAULTS))
    if saved:
        config.update({key:copy.deepcopy(saved[key]) for key in MODEL_FIELDS if key in saved})
    return bool(saved)
