"""Per-conversation KV snapshots for the single llama-server slot.

llama-server keeps one slot (-np 1). Switching conversations replaces its KV
cache, and models with sliding-window or recurrent memory (Gemma 4, Qwen
hybrids) cannot rewind to a shared prefix, so returning to a conversation
re-read the whole prompt (~10 s for 12k tokens on Hiro's GPU). Saving the slot
to disk when another conversation takes it, and restoring it on return, costs
~0.4 s + ~0.6 s instead (measured 2026-11-22, Gemma 4 26B, b12623).

Snapshots contain conversation content: they live in the private data folder,
are bounded by count and total size, and any failure falls back to a normal
(slower) request. llama-server compares the restored tokens with the new
prompt itself, so a stale snapshot is never wrong, only less useful.
"""
import hashlib
import re
import threading
from pathlib import Path

import httpx

from tools.toolkit_support import DATA_DIR

SNAPSHOT_DIR = DATA_DIR / 'prompt-snapshots'
DEFAULT_MAX_FILES = 4
MAX_TOTAL_BYTES = 6 * 1024 ** 3
_SAFE = re.compile(r'[^A-Za-z0-9_-]')


def fingerprint(config, descriptor):
    """Snapshots are only valid for the same model and KV layout."""
    from .settings import chat_profile, RUNTIME_DEFAULTS
    profile = chat_profile(config)
    runtime = {**RUNTIME_DEFAULTS, **config.get('runtime', {})}
    parts = [profile.get('model_sha256') or profile.get('model', ''), descriptor.get('context'),
             descriptor.get('draft_tokens'), runtime['cache_type_k'], runtime['cache_type_v'],
             config.get('projector_sha256') or config.get('projector') or '']
    return hashlib.sha256(repr(parts).encode()).hexdigest()[:16]


class PromptCache:
    """Tracks which conversation owns the slot and swaps snapshots on change.

    Called inside the supervisor lease, so requests are already serialized.
    Only parent conversations are snapshotted; agents and helpers borrow the
    slot and the parent's snapshot is restored when it returns.
    """

    def __init__(self, directory=None, max_files=DEFAULT_MAX_FILES, max_bytes=MAX_TOTAL_BYTES):
        self.directory = Path(directory or SNAPSHOT_DIR)
        self.max_files, self.max_bytes = max_files, max_bytes
        self.lock = threading.Lock()
        self.runner = None   # runner_pid the state below belongs to
        self.holder = None   # snapshot key currently in the slot (None: unknown/helper)
        self.dirty = False   # holder received requests since its snapshot was written

    @staticmethod
    def key_for(info):
        info = info or {}
        conversation = info.get('conversation_id')
        if conversation in (None, '') or info.get('agent_id', 'parent') != 'parent':
            return None
        return _SAFE.sub('_', str(conversation))[:80]

    def filename(self, fp, key):
        return f'{fp}-{key}.bin'

    def before_request(self, url, fp, runner, info, log=print):
        if self.max_files <= 0:
            return
        key = self.key_for(info)
        with self.lock:
            if runner != self.runner:  # New server process: its slot is empty.
                self.runner, self.holder, self.dirty = runner, None, False
            if key is not None and key == self.holder:
                self.dirty = True
                return
            if self.holder is not None and self.dirty:
                self._call(url, 'save', self.filename(fp, self.holder), log)
                self._prune()
            self.holder, self.dirty = key, key is not None
            if key is not None and (self.directory / self.filename(fp, key)).is_file():
                if not self._call(url, 'restore', self.filename(fp, key), log):
                    (self.directory / self.filename(fp, key)).unlink(missing_ok=True)

    def forget(self, conversation_id):
        """Delete snapshots of a conversation (e.g. when it is deleted)."""
        key = self.key_for({'conversation_id': conversation_id})
        if key is None or not self.directory.is_dir():
            return
        for path in self.directory.glob(f'*-{key}.bin'):
            path.unlink(missing_ok=True)
        with self.lock:
            if self.holder == key:
                self.holder, self.dirty = None, False

    def _call(self, url, action, filename, log):
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            response = httpx.post(f'{url.rstrip("/")}/slots/0?action={action}', json={'filename': filename},
                                  timeout=120)
            response.raise_for_status()
            return True
        except Exception as exc:  # A snapshot is an optimization; never fail the request.
            log(f'[prompt cache] {action} {filename} failed: {type(exc).__name__}: {exc}')
            return False

    def _prune(self):
        try:
            files = sorted(self.directory.glob('*.bin'), key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            return
        total = 0
        for index, path in enumerate(files):
            try:
                size = path.stat().st_size
            except OSError:
                continue
            total += size
            if index >= self.max_files or total > self.max_bytes:
                path.unlink(missing_ok=True)


_shared = None
_shared_lock = threading.Lock()


def forget_conversation(conversation_id):
    """Delete a conversation's snapshots even if no request ran in this session."""
    with _shared_lock:
        tracker = _shared or PromptCache()
    tracker.forget(conversation_id)


def shared(config):
    """One tracker per process, sized from runtime settings."""
    global _shared
    from .settings import RUNTIME_DEFAULTS
    limit = {**RUNTIME_DEFAULTS, **config.get('runtime', {})}.get('prompt_snapshots', DEFAULT_MAX_FILES)
    with _shared_lock:
        if _shared is None:
            _shared = PromptCache(max_files=limit)
        _shared.max_files = limit
        return _shared
