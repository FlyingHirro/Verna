# pyright: reportAttributeAccessIssue=false
# (mixin: attributes come from VernaCore.__init__, which pyright cannot see here)
"""The autonomous completion gate: outstanding work and evidence, from facts only.

The regular-expression intent parsing that used to live here (which files a request
"asked for", whether an answer "claimed" a delivery, whether "Node.js" is a file) was
removed: it flagged most clean turns as unverified. Outcomes now come from
``App.evidence`` (files changed, receipts, recorded failures).

Mixed into App.verna_core.VernaCore; methods use state set in its __init__.
"""
import json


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
        if self._failed_mutations:
            errors.append(self._failed_mutations_report())
        if self._verification is not None:
            verification_error = self._verification.completion_error()
            if verification_error:
                errors.append(verification_error)
        from App.evidence import facts
        self._completion_evidence = facts(self)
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
            if entry.get('error'):
                detail += ': ' + entry['error']
            when = f" at {entry['at']}" if entry.get('at') else ''
            lines.append(f"- {entry.get('tool', tool)} {entry.get('target') or target}{when} ({detail})")
        return ('Unresolved failed calls (each could have changed something):\n' + '\n'.join(lines)
                + '\nTo clear one: run that call again successfully. A passing run_tests on the current code also '
                'clears failed commands and the files it tested; verify_artifact clears a file. Failures with '
                'unknown effects (timeout, cancel) clear only by rerunning the same call or verify_artifact.')
