"""Scheduled work, shared by the desktop panel and the model tool."""
import json
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from tools import workspace_store as store
from tools.toolkit_support import schema, prop

SCHEMA = schema('routines', 'Create/list/update/pause/delete scheduled work. Create or modify only when the user requests scheduled work. Runs only while Verna is open. Use ISO date for once; weekly uses weekdays 0=Monday..6=Sunday and HH:MM. Missed runs require manual execution.', {
    'action': prop(enum=['list', 'save', 'pause', 'delete']), 'id': prop(),
    'name': prop(), 'prompt': prop(), 'project_id': prop(),
    'schedule': prop(enum=['once', 'interval', 'weekly']), 'when': prop(),
    'minutes': prop('integer'), 'weekdays': prop('array', items={'type': 'integer'}),
    'clock': prop(), 'timezone': prop(), 'enabled': prop('boolean'),
}, ['action'])


def next_due(item, after=None):
    now = time.time() if after is None else after
    zone = ZoneInfo(item.get('timezone', 'America/Cuiaba'))
    mode = item['schedule']
    if mode == 'once':
        dt = datetime.fromisoformat(item['when'])
        return (dt if dt.tzinfo else dt.replace(tzinfo=zone)).timestamp()
    if mode == 'interval':
        minutes = int(item.get('minutes', 60))
        if minutes < 1:
            raise ValueError('Interval must be at least one minute')
        return now + minutes * 60
    if mode != 'weekly':
        raise ValueError('Invalid schedule')
    days = item.get('weekdays', [4])
    if not days or any(type(day) is not int or not 0 <= day <= 6 for day in days):
        raise ValueError('Select weekdays 0..6')
    hour, minute = map(int, item.get('clock', '09:00').split(':'))
    current = datetime.fromtimestamp(now, zone)
    for offset in range(8):
        date = current.date() + timedelta(days=offset)
        candidate = datetime.combine(date, datetime.min.time(), zone).replace(hour=hour, minute=minute)
        if date.weekday() in days and candidate.timestamp() > now:
            return candidate.timestamp()
    raise ValueError('No next occurrence')


def mutate(args):
    action = args['action']
    if action == 'list':
        return store.listing('routine')
    old = store.get('routine', args.get('id')) if args.get('id') else None
    if action in {'pause', 'delete'}:
        if not old:
            raise ValueError('Routine not found')
        if action == 'delete':
            store.delete('routine', old['id'])
            return {'deleted': True}
        return store.save('routine', {**old, 'enabled': False}, old['id'])
    if action != 'save':
        raise ValueError('Invalid action')
    item = {**(old or {}), **{k: v for k, v in args.items() if k not in {'action', 'id'} }}
    item.setdefault('timezone', 'America/Cuiaba')
    item.setdefault('enabled', True)
    if not str(item.get('name', '')).strip() or not str(item.get('prompt', '')).strip():
        raise ValueError('Name and task required')
    if len(item['prompt']) > 20000 or len(item['name']) > 200:
        raise ValueError('Routine too long')
    if item.get('project_id') and not store.get('project', item['project_id']):
        raise ValueError('Project not found')
    item['next_due'] = next_due(item)
    item['missed'] = False
    return store.save('routine', item, old['id'] if old else None)


def run(args):
    return json.dumps(mutate(args), ensure_ascii=False)
