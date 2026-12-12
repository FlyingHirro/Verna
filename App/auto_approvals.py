"""Turn-local, one-use approvals. Only summaries are durable, never executable requests."""
import copy
import threading

from tools import tool_result

SCHEMA = {'type': 'function', 'function': {
    'name': 'request_access',
    'description': ('In Auto, try the intended tools first. If deferred, finish independent work. '
                    'Then group only still necessary IDs in pending_ids for a single approval. '
                    'Drop alternatives with unneeded_ids. Retry approved calls exactly once.'),
    'parameters': {'type': 'object', 'additionalProperties': False, 'required': ['reason'],
                   'properties': {'reason': {'type': 'string', 'minLength': 1, 'maxLength': 300},
                                  **{name: {'type': 'array', 'items': {'type': 'string'}, 'maxItems': 12}
                                     for name in ('pending_ids', 'unneeded_ids')}}}}}


class ApprovalBatch:
    def __init__(self):
        self._lock = threading.Lock()
        self._pending = {}
        self._approved = {}
        self._declined = set()
        self._next = 0
        self.history = []

    def restore(self, history):
        # Restore summaries only. Active decisions are never resumable grants.
        if self.history:
            raise ValueError('Cannot replace an active approval batch.')
        self.history = [dict(item) for item in history[-40:]]
        self._next = max((int(row['id'][1:]) for row in self.history), default=0)
        for item in self.history:
            if item.get('status') in ('pending', 'approved'):
                item['status'] = 'expired'

    def check(self, key, tool, args):
        with self._lock:
            if key in self._approved:
                self._approved.pop(key)['status'] = 'used'
                return None
            if key in self._declined:
                return tool_result.dumps('This action was declined. Do not retry.', 'declined')
            for ident, pending in self._pending.items():
                if pending[0] == key:
                    break
            else:
                if len(self._pending) >= 12:
                    return tool_result.dumps('Resolve the outstanding IDs with request_access first.', 'blocked')
                self._next += 1
                ident = f'a{self._next}'
                entry = {'id': ident, 'tool': tool, 'status': 'pending'}
                self.history.append(entry)
                self._pending[ident] = (key, copy.deepcopy(args), entry)
            return tool_result.dumps({'pending_id': ident, 'error': 'Deferred. Nothing ran.',
                'next_step': 'Continue independent work. Then call request_access once with pending_ids '
                             'for required actions and unneeded_ids for alternatives. Include a reason.'}, 'blocked')

    def request(self, core, args):
        from tools.tool_protocol import validate_arguments
        validate_arguments(args, SCHEMA['function']['parameters'])
        needed = args.get('pending_ids', [])
        dropped = args.get('unneeded_ids', [])
        ids = needed + dropped
        with self._lock:
            if (not ids or len(set(ids)) != len(ids) or not args['reason'].strip()
                    or not set(ids) <= self._pending.keys()):
                return tool_result.dumps({'error': 'List distinct outstanding IDs and a reason.',
                                          'outstanding': list(self._pending)}, 'error')
            for ident in dropped:
                self._pending.pop(ident)[2]['status'] = 'unneeded'
            if not needed:
                return tool_result.dumps({'dropped': dropped})
            actions = [{'id': ident, 'tool': self._pending[ident][2]['tool'],
                        'args': self._pending[ident][1]} for ident in needed]
            payload = {'reason': args['reason'], 'actions': actions}
            preview = copy.deepcopy(payload)
            answer = core._ask_unattended(core._confirm, 'approve_actions', preview)
            accepted = answer in (True, 'conversation') and preview == payload
            for ident in needed:
                key, _, entry = self._pending.pop(ident)
                if accepted:
                    self._approved[key] = entry
                    entry['status'] = 'approved'
                    core._failed_attempts.pop(key, None)
                else:
                    self._declined.add(key)
                    entry['status'] = 'timeout' if answer is None else 'declined'
            if not accepted:
                return tool_result.dumps('No approval. Do not retry. Report remaining work as incomplete.', 'declined')
            return tool_result.dumps({'approved_once': needed, 'next_step': 'Retry the same calls with identical arguments.'})

    def blocker(self):
        if self._pending:
            return 'Resolve deferred actions via request_access (pending_ids or unneeded_ids): ' + ', '.join(self._pending)
        if self._approved:
            return 'Approved actions have not run. Retry the approved calls with identical arguments.'
        if self._declined:
            return 'Required access was declined or timed out. Finish independent work and report incomplete.'
