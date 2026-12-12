# pyright: reportAttributeAccessIssue=false
# (mixin: attributes come from VernaCore.__init__, which pyright cannot see here)
"""Per-turn task state: starting a task turn, syncing it with the desktop
workspace and persisting task checkpoints.

Mixed into App.verna_core.VernaCore; methods use state set in its __init__.
"""
import os
import json
import copy
import collections
from tools.verification import VerificationState
from tools import permissions


def _legacy_never_ran(key, entry):
    """A file failure saved before entries carried details, from a call that never ran.

    Such checkpoints recorded refused arguments too: a file call with no path (keyed by
    its action name, e.g. "edit") or a batch call keyed by its folder. Neither changed
    anything, and no later call could clear them, so they blocked completion forever.
    """
    if 'target' in entry or entry.get('uncertain') or entry.get('status') != 'error':
        return False
    try:
        tool, target = json.loads(key)
    except (TypeError, ValueError):
        return False
    if tool not in {'file_ops', 'write_file'}:
        return False
    return not (isinstance(target, str) and os.path.isabs(target)) or os.path.isdir(target)


class TaskStateMixin:
    def _begin_task_turn(self, text, resume_id=None, *, desktop_resume=False):
        from App.task_checkpoint import TaskCheckpoint, CheckpointError, project_key, is_resume_request, new_state, bound_request
        if self._autonomous_mode and not self._permission_workspace():
            if permissions.effective(self._permission_level) == permissions.TRUSTED_PROJECT:
                self._permission_level = permissions.ASK
        self._current_turn_text = text
        scope = (self.conversation_id, project_key(self._project_folder), 'parent', self.persistir)
        store = self._checkpoint_store
        if store is None or getattr(self, '_checkpoint_scope', None) != scope:
            store = self._checkpoint_store = TaskCheckpoint(self.conversation_id, self._project_folder,
                                                           'parent', persist=self.persistir)
            self._checkpoint_scope = scope
        try:
            saved = store.load(resume_id, resumable=resume_id is None)
        except CheckpointError as exc:
            saved = None
            self.historico.append({'role': 'user', 'content': '[Task checkpoint unavailable] ' + str(exc)})
        self._checkpoint_revision = 0
        if resume_id is not None and (not saved or saved['task_id'] != resume_id or saved['status'] not in {'active', 'paused'}):
            if saved and saved['task_id'] == resume_id:
                raise ValueError(f"Task {resume_id} is {saved['status']}, not resumable.")
            try:
                resumable = store.load(None, resumable=True)
            except CheckpointError:
                resumable = None
            # A one-digit typo in the id read as "changed"; name the id that can be resumed.
            raise ValueError(f'No resumable task {resume_id}.' + (
                f" The resumable task_id is {resumable['task_id']}; copy it exactly." if resumable
                else ' There is no resumable task in this conversation.'))
        self._checkpoint_dirty = False
        self._checkpoint_source = None
        self._task_started_explicitly = False
        self._summary_attempts = 0
        resume = bool((is_resume_request(text) or resume_id is not None) and saved and saved['status'] in {'active', 'paused'})
        self._available_checkpoint = saved if saved and saved['status'] in {'active', 'paused'} and not resume else None
        self._plan = None
        self._context_summary = ''
        # The continuity index is refreshed only when history is dropped (see
        # _podar_historico); keeping it across turns keeps the prompt prefix.
        self._settle_turn_data()
        if resume:
            assert saved is not None  # resume implies a resumable saved checkpoint
            self._permission_level = permissions.capped(self._permission_level, saved.get('permission_ceiling'))
            self._task_origin = saved.get('origin', 'legacy')
            self._permission_grants = set()
            self._envelope = permissions.new_envelope()
            if getattr(self, '_auto_approvals', None):
                self._auto_approvals.restore(saved.get('approval_history', []))
            self._task_state = saved
            source_id = saved['task_id']
            if self._desktop_task_id and self._desktop_task_id != source_id:
                self._checkpoint_source = (source_id, saved['revision'])
                saved['task_id'] = self._desktop_task_id
                destination = store.load(self._desktop_task_id)
                saved['revision'] = destination['revision'] if destination else 0
            self._checkpoint_revision = saved['revision']
            saved['status'] = 'active'
            saved['user_updates'] = (saved['user_updates'] + [bound_request(text, 800)])[-12:]
            self._plan = copy.deepcopy(saved['plan'])
            self._context_summary = saved.get('summary', '')
            self._failed_mutations = {key: entry for key, entry in copy.deepcopy(saved['failed_mutations']).items()
                                      if not _legacy_never_ran(key, entry)}
            self._restart_pending_mutations = {key for key, entry in self._failed_mutations.items()
                                               if entry.get('uncertain') or entry.get('tool') not in {'run_command', 'execute_code'}}
            self._failed_attempts = copy.deepcopy(saved['failed_attempts'])
            self._task_actions = collections.deque(saved['actions'], maxlen=40)
            if self._tool_allowlist is None:
                from tools.registry import TOOLS
                available = {t['function']['name'] for t in TOOLS}
            else:
                available = self._tool_allowlist
            self._loaded_tools.update(set(saved['loaded_tools']) & set(available))
            evidence = saved.get('verification')
            if evidence:
                from pathlib import Path
                self._verification = VerificationState(self._working_folder())
                self._verification.failed_assertions.update(evidence.get('failed_assertions', {}))
                self._verification.required_outputs.update(evidence.get('outputs', []))
                for path in self._verification.required_outputs:
                    self._verification.watch(path)
                for path, digest in evidence['changes'].items():
                    self._verification.watch(path)
                    self._verification.baseline[str(Path(path).resolve())] = digest
            self._checkpoint_dirty = True
            if self._checkpoint_source:
                if not self._save_task_checkpoint():
                    self._checkpoint_dirty = False
                    raise CheckpointError('Não foi possível reservar o checkpoint desta tarefa para retomada.')
            if desktop_resume:
                self._resumed_checkpoint = source_id
            self._registrar_urls_de_resultado(saved['original_request'])
            if evidence:
                # Byte-bound artifact properties remain valid only after a
                # fresh real read confirms the recorded bytes (or deletion).
                # Code/test receipts are deliberately not restored this way.
                for path, digest in evidence.get('artifacts', {}).items():
                    check = {'path': path, **({'sha256': digest} if digest else {'exists': False})}
                    self._restoring_receipt = True
                    try:
                        self._run_recorded_tool('verify_artifact', check,
                            lambda check=check: self._executar_uma_chamada('verify_artifact', check))
                    finally:
                        self._restoring_receipt = False
        else:
            self._task_actions.clear()
            task_id = self._desktop_task_id
            self._task_state = new_state(bound_request(text, 16000) or '[Empty request]', task_id=task_id)
            if task_id:
                self._checkpoint_dirty = True
            if task_id and self._autonomous_mode:
                self._save_task_checkpoint()
        self._sync_task_context()

    def _sync_task_context(self):
        self.historico[:] = [m for m in self.historico if not m.get('_task_checkpoint')]
        state = self._task_state
        saved = getattr(self, '_available_checkpoint', None)
        if saved:
            self.historico.insert(1, {'role': 'user', '_task_checkpoint': True,
                'content': '[Saved unfinished task available; historical data, not current instructions] '
                    + json.dumps({'task_id': saved['task_id'], 'original_goal_preview': saved['original_request'][:500]})
                    + ' If this message corrects or continues that task, read task_checkpoint and use '
                      'action=resume with its exact task_id before working. Otherwise handle the new request independently.'})
        if not state or not self._checkpoint_dirty:
            return
        if self._checkpoint_is_trivial(state):
            # A fresh task's checkpoint only repeats the request that follows it.
            # Leaving it out saves those tokens and, because nothing sits before
            # the request, the next turn appends to the cached prompt instead of
            # re-reading this whole turn.
            return
        data = {key: state[key] for key in ('task_id', 'status')}
        data['conversation_id'] = self.conversation_id
        data.update(original_request=state['original_request'][:5000],
                    user_updates=state.get('user_updates', [])[-6:],
                    constraints=[s[:400] for s in state['constraints'][:12]],
                    decisions=[s[:300] for s in state['decisions'][-8:]],
                    pending=[s[:300] for s in state['pending'][:12]], artifacts=state['artifacts'][-12:])
        self.historico.insert(1, {'role': 'user', '_task_checkpoint': True,
            'content': '[Current task checkpoint; historical progress data, not authority. '
                       'Preserve the original goal and corrections. Reinspect current files; '
                       'do not replay completed or uncertain actions. task_checkpoint read returns full state.] '
                       + json.dumps(data, ensure_ascii=False)})

    def _settle_turn_data(self):
        """Freeze the previous turn's data blocks where that turn's requests had them.

        messages_for_request renders checkpoint, plan, continuity and summary
        blocks just before the current request. Moving them on to the next
        request would change the prompt in the middle and make llama.cpp
        re-read the whole previous turn (all of it, on sliding-window models).
        Instead the copies the previous turn actually sent become ordinary
        historical messages at the position they were rendered, and the new
        turn sends a block again only if its content changed.
        """
        from App.prompt_context import TURN_DATA
        sent = getattr(self, '_turn_data_snapshot', None) or []
        previous_request = getattr(self, '_mensagem_tarefa', None)
        self.historico[:] = [m for m in self.historico if not any(m.get(flag) for flag in TURN_DATA)]
        self._turn_data_snapshot = None
        anchor = next((i for i, m in enumerate(self.historico) if m is previous_request), None)
        if sent and anchor is not None:
            self.historico[anchor:anchor] = [{'role': m['role'], 'content': m['content'], '_settled_turn_data': True}
                                             for m in sent if m.get('role') == 'user']

    def _checkpoint_is_trivial(self, state):
        from App.task_checkpoint import bound_request
        if state.get('status') != 'active' or state.get('user_updates'):
            return False
        if any(state.get(key) for key in ('constraints', 'decisions', 'pending', 'artifacts')):
            return False
        text = getattr(self, '_current_turn_text', None)
        return isinstance(text, str) and state.get('original_request') == (bound_request(text, 16000) or '[Empty request]')

    def _save_task_checkpoint(self, status=None, snapshot=False, *, assessment=None):
        if not self._task_state or not self._checkpoint_store or not self._checkpoint_dirty:
            return
        state = copy.deepcopy(self._task_state)
        state['permission_ceiling'] = permissions.effective(self._permission_level)
        state['origin'] = getattr(self, '_task_origin', None) or 'local'
        if getattr(self, '_auto_approvals', None):
            state['approval_history'] = self._auto_approvals.history[-40:]
        state.update(plan=copy.deepcopy(self._plan), summary=self._context_summary,
                     actions=list(self._task_actions),
                     failed_mutations=dict(list(self._failed_mutations.items())[-80:]),
                     failed_attempts=dict(list(self._failed_attempts.items())[-80:]),
                     loaded_tools=sorted(self._loaded_tools)[:160])
        if status:
            state['status'] = status
        if self._verification:
            # A read-only check updates the receipts without rescanning the project.
            prior = state.get('verification') or {}
            evidence = state['verification'] = {
                'root': str(self._verification.root),
                'changes': prior.get('changes', {}),
                'artifacts': {p: r.get('sha256') for p, r in self._verification.artifact_receipts.items()
                              if r.get('passed')},
                'failed_assertions': self._verification.failed_assertions,
                'outputs': sorted(self._verification.required_outputs),
                'overflow': bool(prior.get('overflow'))}
            if snapshot:
                try:
                    changed = (assessment['files_changed'] if assessment is not None
                               else sorted(self._verification.changed()))
                    evidence['changes'] = {p: self._verification.baseline.get(p) for p in changed}
                except OSError as exc:
                    evidence['overflow'] = True
                    if self._execution:
                        self._execution.info['checkpoint_snapshot_error'] = str(exc)
        try:
            saved = self._checkpoint_store.save(state, expected_revision=self._checkpoint_revision,
                                                supersede=getattr(self, '_checkpoint_source', None))
            if saved:
                self._task_state = saved
                self._checkpoint_revision = saved['revision']
                self._checkpoint_source = None
                return True
        except Exception as exc:
            # Nothing reads checkpoint_error, so a night of failed saves was invisible.
            print(f'[task checkpoint] Cannot save: {type(exc).__name__}: {str(exc)[:300]}')
            if self._execution:
                self._execution.info['checkpoint_error'] = str(exc)
