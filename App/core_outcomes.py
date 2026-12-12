"""Record observed tool outcomes once for delivery checks and checkpoint recovery."""
import json
import os
import re

from tools import action_log, operation_guard, permissions, tool_result
from tools.registry import requer_confirmacao
from tools.run_tests import take_receipt

# An absolute path a tool reports in plain text ("Chart saved at ..."): a drive path on
# Windows, a /path elsewhere (not the // of a URL).
OUTPUT_PATH_IN_TEXT = (r'[A-Za-z]:[\\/][^\r\n<>"|]+' if os.name == 'nt'
                       else r'(?<![\w:/.~-])/[^\r\n<>"|]+')

class ToolOutcomesMixin:
    def _record_tool_outcome(self, nome, args, resultado, action_id, mutating):
        from App.verna_core import _IDEMPOTENT_TOOLS
        if nome == 'run_tests' and self._verification is not None:
            try:
                self._verification.receipt = take_receipt(tool_result.payload(resultado).get('receipt_id'))
                receipt = self._verification.receipt or {}
                if receipt.get('passed'):
                    for target in list(self._failed_mutations):
                        tool, path = json.loads(target)
                        if tool not in {'file_ops', 'write_file'} or path not in receipt.get('tested_files', []):
                            continue
                        now = operation_guard.stamp(path)
                        if now and now[3] == receipt.get('snapshot', {}).get(path):
                            self._failed_mutations.pop(target, None)
                            self._restart_pending_mutations.discard(target)
            except (ValueError, AttributeError, TypeError):
                self._verification.receipt = None
        if nome == 'verify_artifact' and self._verification is not None:
            from tools.verify_artifact import take_receipt as take_artifact
            payload = tool_result.payload(resultado)
            evidence = take_artifact(payload.get('receipt_id')) if isinstance(payload,dict) else None
            if isinstance(payload, dict) and (evidence or payload.get('assertion_failed')):
                path = (evidence or payload)['path']
                key = self._call_fingerprint(nome, {**args, 'path': path})
                if evidence:
                    self._verification.failed_assertions.pop(key, None)
                elif not getattr(self, '_restoring_receipt', False):
                    self._verification.failed_assertions[key] = {
                        'path': path, 'assertion': ', '.join(sorted(set(args) - {'path'})) or 'format',
                        'sha256': payload.get('sha256')}
            if evidence:
                self._verification.artifact_receipts[evidence['path']] = evidence
                for target in list(self._failed_mutations):
                    if json.loads(target)[1] == evidence['path']:
                        self._failed_mutations.pop(target)
                        self._restart_pending_mutations.discard(target)
        if nome == 'static_check' and self._verification is not None:
            from tools.static_check import take_receipt as take_static
            payload = tool_result.payload(resultado)
            static = take_static(payload.get('receipt_id')) if isinstance(payload, dict) else None
            if static:
                self._verification.static_receipts[static['project']] = static
        fingerprint = self._call_fingerprint(nome,args)
        outcome = tool_result.normalize(resultado)
        if outcome['ok'] and mutating and requer_confirmacao(nome, args, self._permission_workspace()):
            self._task_started_explicitly = True
        if self._verification is not None and outcome['ok'] and mutating:
            from pathlib import Path
            def output_paths(value):
                if isinstance(value,dict):
                    for key,item in value.items():
                        if key in {'path','output_path','saved_path','files','artifacts'}:
                            if isinstance(item,str):yield item
                            elif isinstance(item,list):
                                for element in item:
                                    if isinstance(element,str):yield element
                                    elif isinstance(element,dict):yield from output_paths(element)
                elif isinstance(value,str) and nome in {'create_chart','download_file','download_via_click'}:
                    yield from re.findall(OUTPUT_PATH_IN_TEXT,value)
            for path in list(output_paths(outcome['data']))[:30]:
                try:
                    candidate=Path(path.strip().rstrip(" .'\""))
                    if candidate.is_absolute():self._verification.output(candidate)
                except (OSError,ValueError):pass
        from tools.capabilities import required
        deferred = (outcome['status'] == 'blocked' and isinstance(outcome['data'], dict)
                    and outcome['data'].get('pending_id'))
        if outcome['ok']:
            self._failed_attempts.pop(fingerprint, None)
            if nome in {'file_ops', 'write_file'} and isinstance(args, dict) and 'write' in required(nome, args):
                self._workspace_epoch += 1
        elif not deferred:
            previous = self._failed_attempts.get(fingerprint, {})
            self._failed_attempts[fingerprint] = {'status':outcome['status'], 'count':previous.get('count',0)+1,
                'uncertain': nome not in _IDEMPOTENT_TOOLS and (outcome['status'] in {'timeout','cancelled'}
                                                                or bool(outcome.get('effects'))),
                'epoch': self._workspace_epoch}
        if isinstance(args,dict) and required(nome,args) & {'write','execute'}:
            target = self._mutation_key(nome, args)
            if outcome['ok']:
                self._failed_mutations.pop(target, None)
                self._restart_pending_mutations.discard(target)
            elif outcome['status'] in {'blocked', 'declined'}:
                pass  # A refusal cannot settle an older, attempted mutation.
            elif self._never_ran(nome, outcome):
                pass  # Bad arguments or a program that never started: nothing to resolve.
            else:
                self._failed_mutations[target] = self._failure_entry(nome, args, outcome)
        if outcome['ok'] and not self._tainted and permissions.taints(nome, args, self._permission_workspace()
                                                                   or self._working_folder()):
            self._tainted = True
        if nome == 'process_session' and isinstance(args, dict):
            from tools.process_session import origin
            data = outcome['data']
            source = origin(args.get('session_id'))
            if source and isinstance(data, dict) and data.get('running') is False:
                target = self._mutation_key(source['tool'], source['args'])
                if outcome['ok'] or data.get('terminated'):
                    self._failed_mutations.pop(target, None)
                    self._restart_pending_mutations.discard(target)
                else:
                    self._failed_mutations[target] = {**self._failure_entry(source['tool'], source['args'], outcome),
                                                       'session_id': args.get('session_id')}
        entry = {'id':action_id,'tool':nome,'status':outcome['status']}
        if isinstance(args, dict):
            target = args.get('path') or args.get('destination') or args.get('query') or args.get('session_id')
            if target:
                entry['target'] = str(action_log.redact(target))[:160]
        self._action_continuity.append(entry)
        self._task_actions.append(entry)
        action = {'tool': nome, 'status': outcome['status']}
        data = outcome['data']
        if self._never_ran(nome, outcome):
            action['executed'] = False
        if isinstance(data, dict) and data.get('session_id'):
            if nome in {'run_command', 'execute_code'}:
                action['session_id'] = data['session_id']
            elif nome == 'process_session' and data.get('running') is False:
                for previous in reversed(self._turn_actions):
                    if previous.get('session_id') == data['session_id']:
                        previous['status'] = outcome['status']
                        break
        self._turn_actions.append(action)
        if nome not in {'load_tools', 'skills', 'calculate', 'time_flow', 'task_checkpoint'}:
            self._checkpoint_dirty = True
        terminal_poll = nome == 'process_session' and isinstance(data, dict) and data.get('running') is False
        self._save_task_checkpoint(snapshot=(mutating or terminal_poll))
