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
AGENT_SEPARATOR = '~'  # never produced by _SAFE, so keys cannot collide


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
    Parent conversations and their agents are snapshotted (agents under
    "<conversation>~<agent>", so parallel agents sharing the one slot swap
    their KV in ~1 s instead of re-reading their whole copied history on
    every round). Helpers (agent_id "helper:...") borrow the slot and the
    owner's snapshot is restored when it returns.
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
        agent = str(info.get('agent_id', 'parent'))
        if conversation in (None, '') or agent.startswith('helper:'):
            return None
        key = _SAFE.sub('_', str(conversation))[:80]
        return key if agent == 'parent' else key + AGENT_SEPARATOR + _SAFE.sub('_', agent)[-40:]

    def save_holder(self, url, fp, runner, log=print):
        """Write the slot's current owner to disk before its server process stops."""
        with self.lock:
            if self.max_files <= 0 or runner != self.runner or self.holder is None or not self.dirty:
                return False
            saved = self._call(url, 'save', self.filename(fp, self.holder), log)
            if saved:
                self.dirty = False
                self._prune()
            return saved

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
        for pattern in (f'*-{key}.bin', f'*-{key}{AGENT_SEPARATOR}*.bin'):
            for path in self.directory.glob(pattern):
                path.unlink(missing_ok=True)
        with self.lock:
            if self.holder is not None and (self.holder == key or self.holder.startswith(key + AGENT_SEPARATOR)):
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
        # Conversations are counted and kept first; agent snapshots (short-lived)
        # get their own count and only the space conversations leave.
        conversations = [p for p in files if AGENT_SEPARATOR not in p.stem]
        agents = [p for p in files if AGENT_SEPARATOR in p.stem]
        total = 0
        for group in (conversations, agents):
            for index, path in enumerate(group):
                try:
                    size = path.stat().st_size
                except OSError:
                    continue
                total += size
                if index >= self.max_files or total > self.max_bytes:
                    path.unlink(missing_ok=True)
                    total -= size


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
