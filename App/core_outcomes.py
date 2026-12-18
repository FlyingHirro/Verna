"""Record observed tool outcomes once for delivery checks and checkpoint recovery."""
import json
import os
import re
from pathlib import Path

from tools import action_log, operation_guard, permissions, tool_result
from tools.registry import requer_confirmacao
from tools.run_tests import take_receipt

# An absolute path a tool reports in plain text ("Chart saved at ..."): a drive path on
# Windows, a /path elsewhere (not the // of a URL).
OUTPUT_PATH_IN_TEXT = (r'[A-Za-z]:[\\/][^\r\n<>"|]+' if os.name == 'nt'
                       else r'(?<![\w:/.~-])/[^\r\n<>"|]+')

_BASH_LINE = re.compile(r'^(?:\S*/)?(?:bash|sh): (?:-c: )?line (\d+): (.*)$')
# A line that bash rejected as "command not found" did nothing only if no other part of it
# could act: a redirect opens its file and a separator starts another command first.
_SHELL_ACTIVE = re.compile(r'[;&|<>`$(){}\\]')

# Programs whose non-zero exit is the answer they exist to give: grep exit 1 means "no match
# found", diff exit 1 means "the files differ". The world did not change and the exact form
# of the call can never succeed again, so these must never enter the failed-mutation
# registry and block completion forever (B73). Any other program, exit code or stderr text
# still counts as a failure.
_INHERENT_ANSWER = {'grep', 'egrep', 'fgrep', 'rg', 'diff', 'cmp', 'comm'}


def _inherent_answer(name, args, outcome):
    """A failed command whose non-zero exit is a true answer, with no stderr explaining
    anything else: a grep that found nothing found nothing."""
    if not isinstance(args, dict) or outcome['ok']:
        return False
    data = outcome.get('data')
    if not isinstance(data, dict) or data.get('exit_code') != 1:
        return False
    if any(data.get(flag) for flag in ('running', 'timed_out', 'cancelled', 'terminated')):
        return False
    if str(data.get('stderr') or '').strip():
        return False
    from App.verna_core import VernaCore
    text = VernaCore._command_text(args)
    if text is None:
        return False
    first = next((line for line in text.splitlines() if line.strip() and not line.lstrip().startswith('#')), '')
    tokens = first.split()
    if not tokens:
        return False
    program = tokens[0]
    if '=' in program.split('/')[0]:  # a VAR=value prefix, e.g. LC_ALL=C grep ...
        program = tokens[1] if len(tokens) > 1 else ''
    return Path(program).name in _INHERENT_ANSWER


def _python_never_compiled(args, data):
    """execute_code python whose script did not compile: Python ran none of it.

    A SyntaxError raised while running (compile(), an import) comes with a traceback.
    """
    stderr = str(data.get('stderr') or '')
    return (args.get('language') == 'python' and data.get('exit_code') == 1 and 'Traceback' not in stderr
            and re.search(r'^(?:SyntaxError|IndentationError|TabError): ', stderr, re.M) is not None)


def _bash_never_ran(code, data):
    """bash -c text that stopped at a syntax error before anything could act.

    Bash parses a whole line before running it, so an error on line N means lines 1..N-1
    ran. Those count as harmless only when bash reported each as "command not found" (the
    usual Python-sent-to-bash case) and nothing on them could act anyway.
    """
    if data.get('exit_code') != 2 or str(data.get('stdout') or '').strip():
        return False
    error_line, missing = None, set()
    for line in str(data.get('stderr') or '').splitlines():
        match = _BASH_LINE.match(line.strip())
        if not match:
            continue
        number, message = int(match[1]), match[2]
        if message.startswith('syntax error'):
            opened = re.search(r'command on line (\d+)', message)
            if 'unexpected end of file' in message and not opened:
                return False  # an unclosed quote or block: where it began is unknown
            start = int(opened[1]) if opened else number
            error_line = start if error_line is None else min(error_line, start)
        elif message.endswith(': command not found'):
            missing.add(number)
    if error_line is None:
        return False
    for number, line in enumerate(code.splitlines()[:error_line - 1], 1):
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        if number not in missing or _SHELL_ACTIVE.search(stripped):
            return False
    return True


def changed_nothing(name, args, outcome):
    """A failure that could not have changed anything, though the program or tool started."""
    if not isinstance(args, dict) or outcome['ok']:
        return False
    data = outcome.get('data')
    if name in {'execute_code', 'run_command'} and isinstance(data, dict) and not data.get('running'):
        if any(data.get(flag) for flag in ('timed_out', 'cancelled', 'terminated')):
            return False
        if name == 'execute_code' and _python_never_compiled(args, data):
            return True
        text = args.get('code') if name == 'execute_code' else args.get('command')
        shell_text = name == 'run_command' or args.get('language') == 'shell'
        return shell_text and isinstance(text, str) and _bash_never_ran(text, data)
    if name == 'file_ops' and args.get('action') in {'write', 'append', 'edit'} and not outcome.get('effects'):
        # These only ever write their own target: if it does not exist after the failure,
        # nothing was written. Relative paths resolve against a cwd not known here.
        path = args.get('path')
        if isinstance(path, str) and path.strip():
            target = Path(path).expanduser()
            return target.is_absolute() and not os.path.lexists(target)
    return False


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
            elif (self._never_ran(nome, outcome) or changed_nothing(nome, args, outcome)
                    or _inherent_answer(nome, args, outcome)):
                pass  # Bad arguments, a program that never started, text it never ran, or an
                # exit that is the command's true answer (B73): nothing to resolve.
            else:
                entry = self._failure_entry(nome, args, outcome)
                previous = self._failed_mutations.get(target)
                if previous and (previous.get('status'), previous.get('fingerprint')) == (
                        entry.get('status'), entry.get('fingerprint')):
                    entry['repeats'] = previous.get('repeats', 1) + 1
                self._failed_mutations[target] = entry
        if outcome['ok'] and nome in {'run_command', 'execute_code'}:
            # B73: a successful retry clears the failure even when the text differs in a
            # harmless way ('|| true') or the retry ran through the other command tool.
            command_fp = self._command_fingerprint(args)
            if command_fp:
                for key in [k for k, entry in self._failed_mutations.items()
                            if isinstance(entry, dict) and entry.get('fingerprint') == command_fp]:
                    self._failed_mutations.pop(key, None)
                    self._restart_pending_mutations.discard(key)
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
