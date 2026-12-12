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


def facts(core, assessment=None):
    """{'verification', 'evidence', 'ledger'} for the turn that is ending."""
    actions = list(getattr(core, '_turn_actions', ()))
    commands = [a for a in actions if a.get('tool') in _COMMAND_TOOLS
                and a.get('status') not in ('blocked', 'declined') and a.get('executed', True)]
    ledger = {'files_changed': [], 'checks': [], 'uncovered': [],
              'commands': len(commands), 'failed_commands': sum(a.get('status') != 'ok' for a in commands),
              'failed_changes': len(getattr(core, '_failed_mutations', {}) or {})}
    approvals = getattr(core, '_auto_approvals', None)
    if approvals and approvals.history:
        ledger['approvals'] = [dict(row) for row in approvals.history[-40:]]
    evidence = []
    state = getattr(core, '_verification', None)
    if state is None:
        return {'verification': 'not_applicable', 'evidence': evidence, 'ledger': ledger}
    result = state.assess() if assessment is None else assessment
    ledger.update({key: result[key] for key in ('checks', 'files_changed', 'uncovered', 'missing_outputs', 'expected_outputs', 'verified_outputs')})
    verification = 'not_applicable'
    if ledger['files_changed'] or state.required_outputs or state.failed_assertions:
        verification = 'unverified' if result['error'] else 'verified'
    outcome = {'verification': verification, 'evidence': result['evidence'], 'ledger': ledger}
    if state.failed_assertions:
        failure = next(reversed(state.failed_assertions.values()))
        outcome['verification_detail'] = f"Falha em {failure['assertion']} · {failure['path']}"
    elif ledger['missing_outputs']:
        outcome['verification_detail'] = 'Saída solicitada ausente: ' + ', '.join(ledger['missing_outputs'])
    elif ledger['uncovered']:
        outcome['verification_detail'] = 'Sem verificação: ' + ', '.join(ledger['uncovered'][:5])
    elif verification == 'verified':
        paths = [entry['path'] for entry in result['evidence'] if 'path' in entry]
        detail = 'Arquivos conferidos: ' + ', '.join(paths[:5])
        if len(paths) > 5:
            detail += ' …'
        if any(entry.get('scope') == 'suite' for entry in result['evidence']):
            detail += ' Testes do projeto passaram. A cobertura por arquivo não foi medida.'
        outcome['verification_detail'] = detail
    return outcome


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
    if ledger.get('expected_outputs'):
        parts.append(f"{len(ledger['verified_outputs'])}/{len(ledger['expected_outputs'])} outputs checked")
    if ledger.get('approvals'):
        parts.append('approvals ' + ', '.join(f"{a['tool']} ({a['status']})" for a in ledger['approvals']))
    tests = [c for c in checks if c.get('kind') == 'tests']
    if tests:
        last = tests[-1]
        if last.get('passed'):
            where = 'on the current files' if last.get('current') else 'before the last change'
            count = last.get('tests_run')
            label = f'tests passed ({count})' if count is not None else 'tests passed (count unknown)'
            scope = {'suite': 'suite ', 'selected': 'selected ', 'measured': 'measured '}.get(last.get('scope'), '')
            parts.append(f'{scope}{label} {where}')
        else:
            parts.append('tests failed')
    artifacts = [c for c in checks if c.get('kind') == 'artifact' and c.get('passed') and c.get('current')]
    if any(c for c in checks if c.get('kind') == 'artifact' and not c.get('passed')):
        parts.append('artifact check failed')
    elif artifacts:
        parts.append(_plural(len(artifacts), 'file') + ' verified')
    if changed and not tests and not artifacts:
        parts.append('no check ran')
    if ledger.get('missing_outputs'):
        parts.append('missing output: ' + ', '.join(ledger['missing_outputs']))
    elif ledger.get('uncovered') and (tests or artifacts):
        parts.append(_plural(len(ledger['uncovered']), 'file') + ' unchecked')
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

    return {**ledger, **{key: [short(p) for p in ledger[key] or []]
                         for key in ('files_changed', 'uncovered', 'missing_outputs', 'expected_outputs', 'verified_outputs') if key in ledger}}
