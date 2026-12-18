# pyright: reportAttributeAccessIssue=false
# (mixin: attributes come from VernaCore.__init__, which pyright cannot see here)
"""The autonomous completion gate: outstanding work and evidence, from facts only.

An explicit creation directive can bind a named output before execution.
The final answer is never used to decide which files were requested.

Mixed into App.verna_core.VernaCore; methods use state set in its __init__.
"""
import json
import os
import re
from pathlib import Path

# Deliberately narrow. Match a direct instruction, never an arbitrary filename
# in an explanation, an input or a statement about what to preserve.
_CREATE = re.compile(
    r'^\s*(?:(?:please|por favor)[, ]+)?(?:create|write|crie|escreva)\s+'
    r'(?:(?:the file|a file|o arquivo|um arquivo)\s+)?'
    r'(?:(?P<quote>["\x27\x60])(?P<quoted>[^\r\n]+?)(?P=quote)|(?P<bare>[\w./\\-]+))'
    r'(?=$|[\s.,!])', re.IGNORECASE)


def requested_outputs(request, root):
    """Bind only literal file paths inside this workspace. Never open a path from prose."""
    match = _CREATE.match(request)
    outputs = set()
    while match and len(outputs) < 256:
        name = match['quoted'] or match['bare'].rstrip('.')
        path = Path(name)
        if not path.suffix or '..' in path.parts or any(c in name for c in '*?\x00'):
            break
        target = Path(os.path.abspath(root / path))
        if not target.is_relative_to(root):
            break
        outputs.add(str(target))
        tail = match.string[match.end():]
        separator = re.match(r'\s*(?:,\s*(?:(?:and|e)\s+)?|(?:and|e)\s+)', tail, re.I)
        match = _CREATE.match('create ' + tail[separator.end():]) if separator else None
    return outputs


class DeliveryChecksMixin:
    def _completion_error(self, answer=''):
        """What still blocks status=completed in autonomous mode, or None."""
        errors = []
        evidence = (self._task_state or {}).get('verification')
        if evidence and evidence.get('overflow'):
            errors.append('Previous task changed more files than the checkpoint could retain. '
                          'Inspect the original action history and verify the complete affected project before finishing.')
        if self._plan:
            pending = [item['step'] for item in self._plan['plan'] if item['status'] != 'completed']
            if pending:
                errors.append('Plan still has pending work: ' + '; '.join(pending)
                              + '. Continue it, then update_plan with the observed progress.')
        from tools.process_session import active_sessions, pending_outcomes
        sessions = active_sessions()
        if sessions:
            errors.append('Commands still running: ' + ', '.join(sessions)
                          + '. Use process_session to poll their output and finish or terminate them.')
        pending = pending_outcomes()
        if pending:
            errors.append('Command exit results not yet inspected: ' + ', '.join(pending)
                          + '. Use process_session(action="poll") to inspect the actual exit result.')
        if getattr(self, '_auto_approvals', None):
            blocker = self._auto_approvals.blocker()
            if blocker:
                errors.append(blocker)
        if self._failed_mutations:
            errors.append(self._failed_mutations_report())
        assessment = self._verification.assess() if self._verification is not None else None
        if assessment and assessment['error']:
            errors.append(assessment['error'])
        from App.evidence import facts
        self._completion_assessment = assessment
        self._completion_evidence = facts(self, assessment)
        return '\n'.join(errors) or None

    def _failed_mutations_report(self):
        """Each unresolved failure by name, with how to clear it: the model may no longer see the call."""
        lines = []
        for key, entry in self._failed_mutations.items():
            try:
                tool, target = json.loads(key)
            except (TypeError, ValueError):
                tool, target = entry.get('tool', '?'), key
            detail = entry.get('status', 'error') + (', effects unknown' if entry.get('uncertain') else '')
            if entry.get('repeats', 1) > 1:
                detail += f", seen {entry['repeats']} times"
            if entry.get('error'):
                detail += ': ' + entry['error']
            when = f" at {entry['at']}" if entry.get('at') else ''
            lines.append(f"- {entry.get('tool', tool)} {entry.get('target') or target}{when} ({detail})")
        return ('Unresolved failed calls (each could have changed something):\n' + '\n'.join(lines)
                + '\nTo clear one: run that call again successfully. Only retry when safe. A passing run_tests '
                'can resolve measured files, never unrelated commands. Use verify_artifact for a file.')
