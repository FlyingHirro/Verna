"""Bounded task checkpoints scoped to an existing conversation and project.

Checkpoints are historical data, never executable instructions or permission.
Only the owning core decides to resume them and must verify current state.
"""
import copy
import json
import os
from pathlib import Path
import re
import time
import uuid

from tools import conversation_store

VERSION = 1
MAX_STATE_CHARS = 64_000
STATUSES = {'active', 'paused', 'completed', 'abandoned'}


class CheckpointError(ValueError):
    """Checkpoint could not be restored safely."""


class CheckpointConflict(CheckpointError):
    """Another core updated this conversation's checkpoint."""


def project_key(project):
    return os.path.normcase(str(Path(project or os.getcwd()).expanduser().resolve()))


def is_resume_request(text):
    """Recognize explicit continuation, without guessing from an unrelated turn."""
    if not isinstance(text, str):
        return False
    return bool(re.match(r'^\s*(?:(?:please|por favor|pode)\s+)?'
                         r'(?:continue|continuar|resume|retome|retomar|prossiga|'
                         r'pick\s+up\s+where\s+(?:we|you)\s+left\s+off)\b',
                         text, re.IGNORECASE))


def bound_request(text, limit):
    """Keep an honest excerpt; omitted user constraints remain retrievable."""
    if not isinstance(text, str) or type(limit) is not int:
        raise CheckpointError('Request excerpt requires text and an integer limit.')
    marker = ('\n[Truncated checkpoint excerpt; use conversation_history to retrieve the '
              'full original user message in this conversation before acting on omitted constraints.]')
    if limit < len(marker) + 16:
        raise CheckpointError('Request excerpt budget is too small for a retrieval notice.')
    return text if len(text) <= limit else text[:limit-len(marker)] + marker


def new_state(original_request, task_id=None):
    # Scope is enforced by conversation/project/agent, not by secrecy of this
    # reference. A short ID avoids copy errors in local-model tool arguments.
    state = {'version': VERSION, 'task_id': task_id or ('task-' + uuid.uuid4().hex[:12]),
             'original_request': original_request, 'status': 'active',
             'plan': None, 'constraints': [], 'decisions': [], 'pending': [],
             'artifacts': [], 'actions': [], 'summary': '', 'user_updates': [],
             'failed_mutations': {}, 'failed_attempts': {}, 'loaded_tools': [],
             'verification': None,
             'revision': 0, 'updated_at': time.time()}
    return validate_state(state)


def _text(value, name, limit, *, empty=True):
    if not isinstance(value, str) or len(value) > limit or not empty and not value.strip():
        raise CheckpointError(f'{name} must be text of at most {limit} characters.')


def _strings(value, name, count, length):
    if not isinstance(value, list) or len(value) > count:
        raise CheckpointError(f'{name} must contain at most {count} entries.')
    for entry in value:
        _text(entry, name, length, empty=False)


def validate_state(state):
    if not isinstance(state, dict):
        raise CheckpointError('Checkpoint must be an object.')
    allowed = {'version', 'task_id', 'original_request', 'status', 'plan', 'constraints',
               'decisions', 'pending', 'artifacts', 'actions', 'summary', 'user_updates',
               'failed_mutations', 'failed_attempts', 'loaded_tools', 'verification', 'revision', 'updated_at'}
    if not all(isinstance(key, str) for key in state):
        raise CheckpointError('Checkpoint fields must have text names.')
    if set(state) - allowed:
        raise CheckpointError('Unknown checkpoint fields: ' + ', '.join(sorted(set(state) - allowed)))
    if type(state.get('version')) is not int or state['version'] != VERSION:
        raise CheckpointError('Unsupported checkpoint version.')
    _text(state.get('task_id'), 'task_id', 100, empty=False)
    _text(state.get('original_request'), 'original_request', 16_000, empty=False)
    if not isinstance(state.get('status'), str) or state['status'] not in STATUSES:
        raise CheckpointError('Invalid checkpoint status.')
    if state.get('plan') is not None:
        from tools.update_plan import validate
        try:
            validate(state['plan'])
        except (TypeError, ValueError) as exc:
            raise CheckpointError('Invalid checkpoint plan: ' + str(exc)) from exc
    for name in ('constraints', 'decisions', 'pending'):
        _strings(state.get(name, []), name, 24, 800)
    _strings(state.get('artifacts', []), 'artifacts', 40, 1000)
    _strings(state.get('user_updates', []), 'user_updates', 12, 800)
    _strings(state.get('loaded_tools', []), 'loaded_tools', 160, 100)
    _text(state.get('summary', ''), 'summary', 6000)
    actions = state.get('actions', [])
    if not isinstance(actions, list) or len(actions) > 40:
        raise CheckpointError('actions must contain at most 40 entries.')
    for entry in actions:
        if not isinstance(entry, dict) or set(entry) - {'id', 'tool', 'status', 'target'}:
            raise CheckpointError('Invalid checkpoint action entry.')
        if entry.get('id') is not None and type(entry['id']) is not int:
            raise CheckpointError('Action ID must be an integer.')
        _text(entry.get('tool'), 'action tool', 100, empty=False)
        _text(entry.get('status'), 'action status', 40, empty=False)
        if 'target' in entry:
            _text(entry['target'], 'action target', 1000)
    for name in ('failed_mutations', 'failed_attempts'):
        failures = state.get(name, {})
        if not isinstance(failures, dict) or len(failures) > 80:
            raise CheckpointError(f'{name} must contain at most 80 entries.')
        for key, entry in failures.items():
            _text(key, name + ' key', 1500, empty=False)
            if not isinstance(entry, dict):
                raise CheckpointError('Invalid checkpoint failure entry.')
    verification = state.get('verification')
    if verification is not None:
        if (not isinstance(verification, dict) or set(verification) - {'root', 'changes', 'artifacts', 'overflow'}
                or not isinstance(verification.get('changes'), dict)
                or len(verification['changes']) > 120
                or not isinstance(verification.get('artifacts', {}), dict)
                or len(verification.get('artifacts', {})) > 120
                or type(verification.get('overflow', False)) is not bool):
            raise CheckpointError('Invalid checkpoint verification obligations.')
        _text(verification.get('root'), 'verification root', 1000, empty=False)
        if not Path(verification['root']).is_absolute():
            raise CheckpointError('Verification root must be an absolute path.')
        for collection in ('changes', 'artifacts'):
            for path, digest in verification.get(collection, {}).items():
                _text(path, 'verification path', 1000, empty=False)
                if not Path(path).is_absolute():
                    raise CheckpointError('Verification targets must be absolute paths.')
                if digest is not None and (not isinstance(digest, str)
                                           or re.fullmatch(r'[0-9a-fA-F]{64}', digest) is None):
                    raise CheckpointError('Verification digest must be SHA-256 or null.')
    if type(state.get('revision', 0)) is not int or state.get('revision', 0) < 0:
        raise CheckpointError('Invalid checkpoint revision.')
    if type(state.get('updated_at', 0)) not in (int, float):
        raise CheckpointError('Invalid checkpoint timestamp.')
    try:
        encoded = json.dumps(state, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise CheckpointError('Checkpoint must contain finite JSON values.') from exc
    if len(encoded) > MAX_STATE_CHARS:
        raise CheckpointError(f'Checkpoint exceeds {MAX_STATE_CHARS} characters; summarize older progress.')
    return copy.deepcopy(state)


def apply_update(state, args):
    """Model updates may record progress, never grant authority or mark success."""
    from tools.task_checkpoint import validate_update
    update = validate_update(args)
    result = copy.deepcopy(state)
    result.update(update)
    return validate_state(result)


class TaskCheckpoint:
    def __init__(self, conversation_id=None, project=None, agent='parent', persist=False):
        _text(agent, 'agent', 100, empty=False)
        self.conversation_id = conversation_id
        self.project = project_key(project)
        self.agent = agent
        self.persist = bool(persist and type(conversation_id) is int and conversation_id > 0)
        self._memory = None

    @staticmethod
    def _table(connection):
        connection.execute('''CREATE TABLE IF NOT EXISTS task_checkpoints (
            conversation_id INTEGER NOT NULL, agent TEXT NOT NULL, project TEXT NOT NULL,
            payload TEXT NOT NULL, revision INTEGER NOT NULL, updated_at REAL NOT NULL,
            PRIMARY KEY(conversation_id,agent),
            FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE CASCADE)''')

    def _exists(self, connection):
        return connection.execute('SELECT 1 FROM conversations WHERE id=?',
                                  (self.conversation_id,)).fetchone() is not None

    def load(self):
        if not self.persist:
            return copy.deepcopy(self._memory)
        with conversation_store._conectar() as connection:
            if not self._exists(connection):
                return None
            self._table(connection)
            row = connection.execute('SELECT project,payload FROM task_checkpoints '
                                     'WHERE conversation_id=? AND agent=?',
                                     (self.conversation_id, self.agent)).fetchone()
        if row is None or row[0] != self.project:
            return None
        if len(row[1]) > MAX_STATE_CHARS:
            raise CheckpointError('Stored checkpoint exceeds size limit.')
        try:
            state = json.loads(row[1])
        except (TypeError, ValueError) as exc:
            raise CheckpointError('Stored checkpoint contains invalid JSON.') from exc
        return validate_state(state)

    def save(self, state, expected_revision=None):
        state = validate_state(state)
        previous = self._memory
        if not self.persist:
            revision = previous.get('revision', 0) if previous else 0
            if expected_revision is not None and expected_revision != revision:
                raise CheckpointConflict('Checkpoint changed; load the current state before updating.')
            state.update(revision=revision + 1, updated_at=time.time())
            state = validate_state(state)
            self._memory = state
            return copy.deepcopy(state)
        with conversation_store._conectar() as connection:
            if not self._exists(connection):
                return None  # Never invent a conversation to persist an agent task.
            self._table(connection)
            # The owning store may have just populated its FTS migration in a
            # deferred transaction. Finish schema setup before taking our write
            # lock, then recheck the owner under that lock.
            connection.commit()
            connection.execute('BEGIN IMMEDIATE')
            if not self._exists(connection):
                return None
            row = connection.execute('SELECT revision,project FROM task_checkpoints '
                                     'WHERE conversation_id=? AND agent=?',
                                     (self.conversation_id, self.agent)).fetchone()
            revision = row[0] if row and row[1] == self.project else 0
            if expected_revision is not None and expected_revision != revision:
                raise CheckpointConflict('Checkpoint changed; load the current state before updating.')
            state.update(revision=revision + 1, updated_at=time.time())
            state = validate_state(state)
            payload = json.dumps(state, ensure_ascii=False, allow_nan=False)
            connection.execute('''INSERT INTO task_checkpoints
                (conversation_id,agent,project,payload,revision,updated_at) VALUES (?,?,?,?,?,?)
                ON CONFLICT(conversation_id,agent) DO UPDATE SET project=excluded.project,
                payload=excluded.payload,revision=excluded.revision,updated_at=excluded.updated_at''',
                (self.conversation_id, self.agent, self.project, payload, state['revision'], state['updated_at']))
        return copy.deepcopy(state)

    def clear(self):
        self._memory = None
        if self.persist:
            with conversation_store._conectar() as connection:
                if not self._exists(connection):
                    return
                self._table(connection)
                connection.execute('DELETE FROM task_checkpoints WHERE conversation_id=? AND agent=? AND project=?',
                                   (self.conversation_id, self.agent, self.project))
