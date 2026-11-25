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


class TaskStateMixin:
    def _begin_task_turn(self, text, resume_id=None, *, desktop_resume=False):
        from App.task_checkpoint import TaskCheckpoint, CheckpointError, project_key, is_resume_request, new_state, bound_request
        self._current_turn_text = text
        scope = (self.conversation_id, project_key(self._project_folder), self._agent_id, self.persistir)
        store = self._checkpoint_store
        if store is None or getattr(self, '_checkpoint_scope', None) != scope:
            store = self._checkpoint_store = TaskCheckpoint(self.conversation_id, self._project_folder,
                                                           self._agent_id, persist=self.persistir)
            self._checkpoint_scope = scope
        try:
            saved = store.load(resume_id, resumable=resume_id is None)
        except CheckpointError as exc:
            saved = None
            self.historico.append({'role': 'user', 'content': '[Task checkpoint unavailable] ' + str(exc)})
        self._checkpoint_revision = 0
        if resume_id is not None and (not saved or saved['task_id'] != resume_id or saved['status'] not in {'active', 'paused'}):
            raise ValueError('Saved task changed or is no longer resumable. Read the current scoped checkpoint again.')
        self._checkpoint_dirty = False
        self._checkpoint_source = None
        self._task_started_explicitly = False
        self._summary_attempts = 0
        resume = bool((is_resume_request(text) or resume_id is not None) and saved and saved['status'] in {'active', 'paused'})
        self._available_checkpoint = saved if saved and saved['status'] in {'active', 'paused'} and not resume else None
        self._plan = None
        self._context_summary = ''
        self._continuity_snapshot = None
        self.historico[:] = [m for m in self.historico if not m.get('_task_checkpoint')
                            and not m.get('_plan_context') and not m.get('_context_summary')]
        if resume:
            assert saved is not None  # resume implies a resumable saved checkpoint
            self._task_state = saved
            source_id = saved['task_id']
            if self._agent_id == 'parent' and self._desktop_task_id and self._desktop_task_id != source_id:
                self._checkpoint_source = (source_id, saved['revision'])
                saved['task_id'] = self._desktop_task_id
                destination = store.load(self._desktop_task_id)
                saved['revision'] = destination['revision'] if destination else 0
            self._checkpoint_revision = saved['revision']
            saved['status'] = 'active'
            saved['user_updates'] = (saved['user_updates'] + [bound_request(text, 800)])[-12:]
            self._plan = copy.deepcopy(saved['plan'])
            self._context_summary = saved.get('summary', '')
            self._failed_mutations = copy.deepcopy(saved['failed_mutations'])
            self._restart_pending_mutations = set(self._failed_mutations)
            self._failed_attempts = copy.deepcopy(saved['failed_attempts'])
            self._task_actions = collections.deque(saved['actions'], maxlen=40)
            available = self._nomes_de_tools if self._tool_allowlist is None else self._tool_allowlist
            self._loaded_tools.update(set(saved['loaded_tools']) & set(available))
            evidence = saved.get('verification')
            if evidence:
                from pathlib import Path
                self._verification = VerificationState(self._working_folder())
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
                    self._run_recorded_tool('verify_artifact', check,
                        lambda check=check: self._executar_uma_chamada('verify_artifact', check))
        else:
            self._task_actions.clear()
            task_id = self._desktop_task_id if self._agent_id == 'parent' else None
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

    def _save_task_checkpoint(self, status=None, snapshot=False):
        if not self._task_state or not self._checkpoint_store or not self._checkpoint_dirty:
            return
        state = copy.deepcopy(self._task_state)
        state.update(plan=copy.deepcopy(self._plan), summary=self._context_summary,
                     actions=list(self._task_actions),
                     failed_mutations=dict(list(self._failed_mutations.items())[-80:]),
                     failed_attempts=dict(list(self._failed_attempts.items())[-80:]),
                     loaded_tools=sorted(self._loaded_tools)[:160])
        if status:
            state['status'] = status
        if snapshot and self._verification:
            prior = state.get('verification') or {}
            try:
                changed = sorted(self._verification.changed())
                state['verification'] = {'root': str(self._verification.root),
                    'changes': {p: self._verification.baseline.get(p) for p in changed[:120]},
                    'artifacts': {p: receipt.get('sha256') for p, receipt in
                                  list(self._verification.artifact_receipts.items())[-120:] if receipt.get('passed')},
                    'overflow': bool(prior.get('overflow')) or len(changed) > 120}
            except OSError as exc:
                state['verification'] = {'root': str(self._verification.root),
                    'changes': prior.get('changes', {}), 'artifacts': prior.get('artifacts', {}), 'overflow': True}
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
        except ValueError as exc:
            if self._execution:
                self._execution.info['checkpoint_error'] = str(exc)
        except Exception as exc:
            if self._execution:
                self._execution.info['checkpoint_error'] = str(exc)
