"""Read-only, conversation-scoped projections of the persisted tool audit."""
import json

from App import file_undo
from tools import action_log, tool_result, workspace_store as store


def _object(value):
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value or '{}')
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def snapshot(conversation_id, before=None, task_id=None):
    rows = action_log.list_actions(conversation_id, before, limit=100)
    tasks = store.listing('task', conversation_id=conversation_id)
    latest = (next((t for t in tasks if t['id'] == task_id), None)
              if task_id else max(tasks, key=lambda t: t.get('started', 0), default=None))
    next_before = rows[-1]['id'] if len(rows) == 100 else None
    if task_id:
        rows = [row for row in rows if latest and row['started'] >= latest['started']
                and (not latest.get('finished') or row['started'] <= latest['finished'])]
    task = {k: latest.get(k) for k in ('id', 'objective', 'status', 'step', 'pending', 'started',
            'response_delivered', 'verification', 'verification_detail')} if latest else None
    if task and latest.get('ledger'):
        ledger = latest['ledger']
        task['suite_passed'] = any(c.get('scope') == 'suite' and c.get('current') and c.get('passed')
                                   for c in ledger.get('checks', ()))
        task['expected_outputs'] = ledger.get('expected_outputs', [])
        task['verified_count'] = len(ledger.get('verified_outputs', []))
    undo_tasks, undo_actions = file_undo.listing(conversation_id, tasks) if not task_id else ([], {})
    changes, browsers, plan = [], [], None
    for row in rows:
        args = _object(row['arguments'])
        result = _object(tool_result.payload(row['result']))
        common = {k: row[k] for k in ('id', 'tool', 'status', 'started')}
        if row['tool'] == 'update_plan' and plan is None and row['status'] == 'returned':
            if result.get('recorded') and isinstance(result.get('plan'), list) and (not task or row['started'] >= (task['started'] or 0)):
                plan = {**common, 'steps': result['plan'], 'explanation': result.get('explanation', '')}
                if result.get('outputs'):
                    plan['outputs'] = result['outputs']
        if row['tool'] == 'write_file' or (row['tool'] == 'file_ops' and args.get('action') in {'write', 'append', 'edit', 'move', 'rename', 'delete', 'mkdir'}):
            undo = undo_actions.get(row['id'])
            changes.append({**common, 'action': args.get('action', 'write'),
                'path': args.get('path', result.get('path', '')), 'destination': args.get('destination'),
                'undo': {k: undo[k] for k in ('task_id', 'state', 'detail')} if undo else None,
                'preview': bool(args.get('dry_run') or result.get('dry_run')),
                'diff': result.get('diff') if isinstance(result.get('diff'), str) else None,
                'diff_truncated': bool(result.get('diff_truncated')),
                'result': str(row['result'] or 'Aguardando resultado')[:12000]})
        if row['tool'] == 'browser' and row['status'] == 'returned':
            session = result.get('session') or result.get('closed')
            if session and (result.get('closed') == session or isinstance(result.get('tabs'), list)):
                browsers.append({**common, 'session': session, 'closed': result.get('closed') == session,
                    'tabs': [{k: tab.get(k) for k in ('tab', 'tab_id', 'url', 'active')} for tab in result.get('tabs', []) if isinstance(tab, dict)],
                    'url': result.get('url'), 'title': result.get('title')})
    return {'conversation_id': conversation_id, 'task': task, 'plan': plan,
            'changes': changes, 'browsers': browsers, 'undo_tasks': undo_tasks,
            'next_before': next_before}
