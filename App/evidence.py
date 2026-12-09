"""The evidence ledger: what a turn actually did, built from facts, never from prose.

Files changed come from the filesystem snapshot taken before the first change, checks
from the receipts real test runs and artifact verifications produced, commands and
failures from the recorded tool outcomes. Nothing here reads the request or the answer:
the old regex-based delivery check guessed intent from wording and flagged most clean
turns as "unverified". The ledger states facts; the user (or the autonomous gate)
judges them.
"""
import os
from pathlib import Path

_COMMAND_TOOLS = {'run_command', 'execute_code'}


def _test_check(receipt, current, snapshots_match):
    return {'kind': 'tests', 'project': receipt.get('project'), 'runner': receipt.get('runner', 'python'),
            'passed': bool(receipt.get('passed')), 'tests_run': receipt.get('tests_run', 0),
            'current': snapshots_match}


def facts(core):
    """{'verification', 'evidence', 'ledger'} for the turn that is ending."""
    actions = list(getattr(core, '_turn_actions', ()))
    commands = [a for a in actions if a.get('tool') in _COMMAND_TOOLS]
    ledger = {'files_changed': [], 'checks': [], 'uncovered': [],
              'commands': len(commands), 'failed_commands': sum(a.get('status') != 'ok' for a in commands),
              'failed_changes': len(getattr(core, '_failed_mutations', {}) or {})}
    evidence = []
    state = getattr(core, '_verification', None)
    if state is None:
        return {'verification': 'not_applicable', 'evidence': evidence, 'ledger': ledger}
    snapshots = {}
    current = state.current(snapshots)
    changed = sorted(state.changed(current))
    ledger['files_changed'] = changed
    covered = set()
    for path, receipt in state.artifact_receipts.items():
        fresh = bool(receipt.get('passed')) and receipt.get('sha256') == current.get(path)
        ledger['checks'].append({'kind': 'artifact', 'path': path, 'passed': bool(receipt.get('passed')),
                                 'current': fresh})
        if fresh and path in changed:
            covered.add(path)
            evidence.append({'kind': 'artifact', 'path': path, 'sha256': current.get(path)})
    for receipt in getattr(state, '_receipts', {}).values():
        snapshot = receipt.get('snapshot') or {}
        project = Path(str(receipt.get('project') or '')).resolve()
        in_project = [p for p in changed if Path(p).is_relative_to(project)]
        fresh = all(snapshot.get(p) == current.get(p) for p in in_project)
        ledger['checks'].append(_test_check(receipt, current, fresh))
        if receipt.get('passed') and fresh:
            for path in in_project:
                if path not in covered and path in current:
                    covered.add(path)
                    evidence.append({'kind': 'tests', 'path': path, 'sha256': current.get(path)})
    for receipt in getattr(state, 'static_receipts', {}).values():
        project = Path(str(receipt.get('project') or '')).resolve()
        inside = [p for p in changed if Path(p).is_relative_to(project)]
        fresh = all(receipt.get('snapshot', {}).get(p) == current.get(p) for p in inside)
        ledger['checks'].append({'kind': 'static', 'project': str(project), 'mode': receipt.get('mode'),
                                 'passed': bool(receipt.get('passed')), 'current': fresh,
                                 'issues': receipt.get('issues', 0)})
        if receipt.get('passed') and fresh:
            evidence.append({'kind': 'static', 'project': str(project), 'mode': receipt.get('mode')})
    ledger['uncovered'] = [p for p in changed if p not in covered]
    if not changed:
        verification = 'not_applicable'
    else:
        verification = 'verified' if not ledger['uncovered'] else 'unverified'
    return {'verification': verification, 'evidence': evidence[:120], 'ledger': ledger}


def _plural(count, word):
    return f'{count} {word}' + ('' if count == 1 else 's')


def ledger_line(ledger):
    """One plain line for the TUI: what changed and what checked it ('' for a pure chat turn)."""
    if not isinstance(ledger, dict):
        return ''
    changed = ledger.get('files_changed') or []
    checks = ledger.get('checks') or []
    parts = []
    if changed:
        parts.append(_plural(len(changed), 'file') + ' changed')
    tests = [c for c in checks if c.get('kind') == 'tests']
    if tests:
        last = tests[-1]
        if last.get('passed'):
            where = 'on the current files' if last.get('current') else 'before the last change'
            parts.append(f"tests passed ({last.get('tests_run', 0)}) {where}")
        else:
            parts.append('tests failed')
    artifacts = [c for c in checks if c.get('kind') == 'artifact' and c.get('passed') and c.get('current')]
    if artifacts:
        parts.append(_plural(len(artifacts), 'file') + ' verified')
    if changed and not tests and not artifacts:
        parts.append('no check ran')
    if ledger.get('failed_commands'):
        parts.append(_plural(ledger['failed_commands'], 'command') + ' failed')
    if ledger.get('failed_changes'):
        parts.append(_plural(ledger['failed_changes'], 'change') + ' failed')
    return ' · '.join(parts)


def short_paths(ledger, root):
    """The ledger with paths relative to ``root`` where possible (for display and transport)."""
    if not isinstance(ledger, dict) or not root:
        return ledger

    def short(path):
        try:
            return os.path.relpath(path, root) if Path(path).is_relative_to(Path(root)) else path
        except (ValueError, TypeError):
            return path

    return {**ledger, 'files_changed': [short(p) for p in ledger.get('files_changed') or []],
            'uncovered': [short(p) for p in ledger.get('uncovered') or []]}
