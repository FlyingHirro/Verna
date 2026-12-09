"""Single model configuration, read at application startup."""
import os
import threading

MODEL = os.environ.get('VERNA_MODEL', '').strip() or 'local-chat'
VISION_MODEL = os.environ.get('VERNA_VISION_MODEL', '').strip() or MODEL
EMBED_MODEL = os.environ.get('VERNA_EMBED_MODEL', '').strip() or 'local-embeddings'

# Time limits in seconds. Deadlines, not idle timeouts. Precedence: environment
# variable > value saved in Settings > default. Read on every use, so a change
# in Settings applies to the next model call without a restart.
TIMEOUTS = {
    'task': ('VERNA_TASK_TIMEOUT', 3600),             # whole turn, tools included; caps the others
    'chat': ('VERNA_CHAT_TIMEOUT', 3600),             # one model call in normal chat
    'autonomous': ('VERNA_AUTONOMOUS_TIMEOUT', 12000), # one model call in autonomous mode
    'tool_creation': ('VERNA_TOOL_CREATION_TIMEOUT', 1800),
    # Whole autonomous turn, in place of 'task': an unattended run is meant to go all night.
    'autonomous_task': ('VERNA_AUTONOMOUS_TASK_TIMEOUT', 7 * 86400),
}
_SETTING_ID = 'timeouts'
_lock = threading.Lock()
_saved = None


def _saved_values():
    global _saved
    with _lock:
        if _saved is None:
            try:
                from tools import workspace_store  # lazy: workspace_store imports this module indirectly
                _saved = dict(workspace_store.get('setting', _SETTING_ID) or {})
            except Exception:  # An unreadable store falls back to defaults.
                _saved = {}
        return _saved


def timeout_settings():
    """Every limit with its effective value and where it came from."""
    saved = _saved_values()
    result = {}
    for key, (variable, default) in TIMEOUTS.items():
        raw = os.environ.get(variable, '').strip()
        if raw:
            value, source = float(raw), 'env'  # Invalid environment values raise, as before.
        elif isinstance(saved.get(key), (int, float)) and saved[key] > 0:
            value, source = float(saved[key]), 'saved'
        else:
            value, source = float(default), 'default'
        result[key] = {'seconds': max(1.0, value), 'source': source, 'variable': variable, 'default': default}
    return result


def timeout(key):
    return timeout_settings()[key]['seconds']


def save_timeouts(values):
    """Persist limits from Settings. Unknown keys and non-positive values are refused."""
    global _saved
    clean = {}
    for key, value in (values or {}).items():
        if key not in TIMEOUTS:
            raise ValueError(f'Prazo desconhecido: {key!r}')
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 1 <= value <= 7 * 86400:
            raise ValueError(f'Prazo inválido para {key}: use de 1 segundo a 7 dias.')
        clean[key] = float(value)
    from tools import workspace_store
    merged = {**_saved_values(), **clean}
    workspace_store.save('setting', merged, _SETTING_ID)
    with _lock:
        _saved = merged
    return timeout_settings()
