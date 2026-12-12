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
STATUSES = {'active', 'paused', 'completed', 'abandoned', 'superseded'}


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
                         r'(?:continue|continuar|resume|retome|retomar|prossiga|keep\s+(?:going|working)|'
                         r'go\s+on|carry\s+on|'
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
               'failed_mutations', 'failed_attempts', 'loaded_tools', 'verification', 'revision', 'updated_at',
               'permission_ceiling', 'approval_history', 'origin'}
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
    if 'origin' in state:
        _text(state['origin'], 'origin', 100, empty=False)
    if 'permission_ceiling' in state:
        from tools.permissions import LEVELS
        if state['permission_ceiling'] not in LEVELS:
            raise CheckpointError('Invalid permission ceiling.')
    history = state.get('approval_history', [])
    if not isinstance(history, list) or len(history) > 40 or any(not isinstance(row, dict) for row in history):
        raise CheckpointError('Invalid approval history.')
    for item in history:
        if (set(item) != {'id', 'tool', 'status'} or not isinstance(item['id'], str)
                or not re.fullmatch(r'a[0-9]{1,12}', item['id'])
                or item['status'] not in ('pending', 'unneeded', 'approved', 'used', 'timeout', 'declined', 'expired')):
            raise CheckpointError('Invalid approval entry.')
        _text(item['tool'], 'approval tool', 100, empty=False)
    verification = state.get('verification')
    if verification is not None:
        if (not isinstance(verification, dict) or set(verification) - {'root', 'changes', 'artifacts', 'overflow', 'failed_assertions', 'outputs'}
                or not isinstance(verification.get('changes'), dict)
                or len(verification['changes']) > 100_000
                or not isinstance(verification.get('artifacts', {}), dict)
                or len(verification.get('artifacts', {})) > 100_000
                or type(verification.get('overflow', False)) is not bool):
            raise CheckpointError('Invalid checkpoint verification obligations.')
        _text(verification.get('root'), 'verification root', 1000, empty=False)
        if not Path(verification['root']).is_absolute():
            raise CheckpointError('Verification root must be an absolute path.')
        failures = verification.get('failed_assertions', {})
        if not isinstance(failures, dict) or any(
                not isinstance(entry, dict) or set(entry) != {'path', 'assertion', 'sha256'}
                or not isinstance(entry['path'], str) or not Path(entry['path']).is_absolute()
                or not isinstance(entry['assertion'], str)
                or (entry['sha256'] is not None and (not isinstance(entry['sha256'], str)
                    or not re.fullmatch(r'[0-9a-f]{64}', entry['sha256']))) for entry in failures.values()):
            raise CheckpointError('Invalid artifact assertions.')
        _strings(verification.get('outputs', []), 'verification outputs', 256, 1000)
        if any(not Path(path).is_absolute() for path in verification.get('outputs', [])):
            raise CheckpointError('Invalid output path.')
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
        # Evidence lives in its own row under the same transaction and foreign key.
        encoded = json.dumps({**state, 'verification': None}, ensure_ascii=False, allow_nan=False)
        if len(json.dumps(verification, ensure_ascii=False, allow_nan=False)) > 32_000_000:
            raise CheckpointError('Verification evidence exceeds storage limit.')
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
        self._memory = {}

    @staticmethod
    def _table(connection):
        columns = connection.execute('PRAGMA table_info(task_checkpoints)').fetchall()
        if columns and not any(column[1] == 'task_id' for column in columns):
            connection.commit()
            connection.execute('BEGIN IMMEDIATE')
            columns = connection.execute('PRAGMA table_info(task_checkpoints)').fetchall()
            if not any(column[1] == 'task_id' for column in columns):
                connection.execute('ALTER TABLE task_checkpoints RENAME TO legacy_task_checkpoints')
                TaskCheckpoint._create_table(connection)
                connection.execute('''INSERT INTO task_checkpoints
                    SELECT conversation_id,agent,project,
                           coalesce(CASE WHEN json_valid(payload) THEN json_extract(payload,'$.task_id') END,''),
                           payload,revision,updated_at,1 FROM legacy_task_checkpoints''')
                connection.execute('DROP TABLE legacy_task_checkpoints')
            connection.commit()
        else:
            TaskCheckpoint._create_table(connection)

    @staticmethod
    def _create_table(connection):
        connection.execute('''CREATE TABLE IF NOT EXISTS task_checkpoints (
            conversation_id INTEGER NOT NULL, agent TEXT NOT NULL, project TEXT NOT NULL,
            task_id TEXT NOT NULL, payload TEXT NOT NULL, revision INTEGER NOT NULL, updated_at REAL NOT NULL,
            legacy INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(conversation_id,agent,project,task_id),
            FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE CASCADE)''')

        connection.execute('''CREATE TABLE IF NOT EXISTS task_verification (
            conversation_id INTEGER NOT NULL, agent TEXT NOT NULL, project TEXT NOT NULL,
            task_id TEXT NOT NULL, evidence TEXT NOT NULL,
            PRIMARY KEY(conversation_id, agent, project, task_id),
            FOREIGN KEY(conversation_id, agent, project, task_id)
            REFERENCES task_checkpoints(conversation_id, agent, project, task_id) ON DELETE CASCADE)''')

    def _exists(self, connection):
        return connection.execute('SELECT 1 FROM conversations WHERE id=?',
                                  (self.conversation_id,)).fetchone() is not None

    def load(self, task_id=None, *, resumable=False, legacy=False):
        if not self.persist:
            if legacy:
                return None
            candidates = [state for state in self._memory.values()
                          if (task_id is None or state['task_id'] == task_id)
                          and (not resumable or state['status'] in {'active', 'paused'})]
            return copy.deepcopy(max(candidates, key=lambda state: state['updated_at'], default=None))
        with conversation_store._conectar() as connection:
            if not self._exists(connection):
                return None
            self._table(connection)
            parameters = (self.conversation_id, self.agent, self.project)
            query = '''SELECT task_id,payload,evidence FROM task_checkpoints
                       LEFT JOIN task_verification USING(conversation_id,agent,project,task_id)
                       WHERE conversation_id=? AND agent=? AND project=?'''
            if task_id is not None:
                query += ' AND task_id=?'
                parameters += (task_id,)
            if legacy:
                query += ' AND legacy=1'
            if resumable:
                query += " AND CASE WHEN json_valid(payload) THEN json_extract(payload,'$.status') IN ('active','paused') ELSE 1 END"
            row = connection.execute(query + ' ORDER BY updated_at DESC LIMIT 1', parameters).fetchone()
        if row is None:
            return None
        if len(row[1]) > MAX_STATE_CHARS:
            raise CheckpointError('Stored checkpoint exceeds size limit.')
        try:
            state = json.loads(row[1])
            if isinstance(state, dict) and state.get('verification') == 'external':
                if not row[2]:
                    raise CheckpointError('Missing checkpoint verification data.')
                state['verification'] = json.loads(row[2])
        except (TypeError, ValueError) as exc:
            raise CheckpointError('Stored checkpoint contains invalid JSON.') from exc
        state = validate_state(state)
        if row[0] != state['task_id']:
            raise CheckpointError('Stored checkpoint task identity does not match.')
        return state

    def save(self, state, expected_revision=None, *, supersede=None):
        state = validate_state(state)
        if not self.persist:
            previous = self._memory.get(state['task_id'])
            revision = previous.get('revision', 0) if previous else 0
            if expected_revision is not None and expected_revision != revision:
                raise CheckpointConflict('Checkpoint changed; load the current state before updating.')
            state.update(revision=revision + 1, updated_at=time.time())
            state = validate_state(state)
            if supersede and supersede[0] != state['task_id']:
                source_id, source_revision = supersede
                original = self._memory.get(source_id)
                if not original or original['revision'] != source_revision or original['status'] not in {'active', 'paused'}:
                    raise CheckpointConflict('The checkpoint changed before it could be resumed.')
                self._memory[source_id] = {**original, 'status': 'superseded', 'revision': source_revision + 1}
            self._memory[state['task_id']] = state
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
            scope = (self.conversation_id, self.agent, self.project, state['task_id'])
            row = connection.execute('SELECT revision FROM task_checkpoints '
                                     'WHERE conversation_id=? AND agent=? AND project=? AND task_id=?',
                                     scope).fetchone()
            revision = row[0] if row else 0
            if expected_revision is not None and expected_revision != revision:
                raise CheckpointConflict('Checkpoint changed; load the current state before updating.')
            if supersede and supersede[0] != state['task_id']:
                source_id, source_revision = supersede
                source = connection.execute('''SELECT payload,revision FROM task_checkpoints
                    WHERE conversation_id=? AND agent=? AND project=? AND task_id=?''',
                    (*scope[:3], source_id)).fetchone()
                if not source or source[1] != source_revision:
                    raise CheckpointConflict('The checkpoint changed before it could be resumed.')
                original = json.loads(source[0])
                validate_state({**original, 'verification': None} if original.get('verification') == 'external' else original)
                if original['status'] not in {'active', 'paused'}:
                    raise CheckpointConflict('The checkpoint is no longer resumable.')
                original.update(status='superseded', revision=source_revision + 1)
                connection.execute('''UPDATE task_checkpoints SET payload=?,revision=?
                    WHERE conversation_id=? AND agent=? AND project=? AND task_id=?''',
                    (json.dumps(original, ensure_ascii=False), original['revision'], *scope[:3], source_id))
            state.update(revision=revision + 1, updated_at=time.time())
            state = validate_state(state)
            state_row = state.copy()
            if state.get('verification') is not None:
                state_row['verification'] = 'external'
            payload = json.dumps(state_row, ensure_ascii=False, allow_nan=False)
            connection.execute('''INSERT INTO task_checkpoints
                (conversation_id,agent,project,task_id,payload,revision,updated_at) VALUES (?,?,?,?,?,?,?)
                ON CONFLICT(conversation_id,agent,project,task_id) DO UPDATE SET
                payload=excluded.payload,revision=excluded.revision,updated_at=excluded.updated_at''',
                (*scope, payload, state['revision'], state['updated_at']))
            if state.get('verification') is not None:
                connection.execute('''INSERT OR REPLACE INTO task_verification VALUES(?,?,?,?,?)''',
                                   (*scope, json.dumps(state['verification'], ensure_ascii=False)))
            else:
                connection.execute('''DELETE FROM task_verification
                    WHERE conversation_id=? AND agent=? AND project=? AND task_id=?''', scope)
        return copy.deepcopy(state)

    def clear(self, task_id=None):
        saved = self.load(task_id)
        if not saved:
            return
        self._memory.pop(saved['task_id'], None)
        if self.persist:
            with conversation_store._conectar() as connection:
                if not self._exists(connection):
                    return
                self._table(connection)
                connection.execute('DELETE FROM task_checkpoints WHERE conversation_id=? AND agent=? AND project=? AND task_id=?',
                                   (self.conversation_id, self.agent, self.project, saved['task_id']))
