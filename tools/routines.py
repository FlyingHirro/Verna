"""Scheduled work, shared by the desktop panel and the model tool."""
import json
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from tools import workspace_store as store
from tools.toolkit_support import schema, prop

SCHEMA = schema('routines', 'Create/list/update/pause/delete scheduled or event-triggered work. Create or modify only when the user requests it. Runs only while Verna is open. Use ISO date for once; weekly uses weekdays 0=Monday..6=Sunday and HH:MM. Missed runs require manual execution. schedule=event runs the prompt when trigger fires: {"type":"folder","path":...,"pattern":"*.pdf"}, {"type":"gmail","query":"from:x is:unread","minutes":5}, {"type":"webhook"} (local URL + secret shown in Routines), or {"type":"system","event":"process_started|process_stopped|usb_inserted|battery_low|unlocked","process":"name.exe","threshold":20}. Optional trigger.cooldown_seconds (default 60).', {
    'action': prop(enum=['list', 'save', 'pause', 'delete']), 'id': prop(),
    'name': prop(), 'prompt': prop(), 'project_id': prop(),
    'schedule': prop(enum=['once', 'interval', 'weekly', 'event']), 'when': prop(),
    'minutes': prop('integer'), 'weekdays': prop('array', items={'type': 'integer'}),
    'clock': prop(), 'timezone': prop(), 'enabled': prop('boolean'),
    'trigger': prop('object'),
}, ['action'])

TRIGGER_TYPES = {'folder', 'gmail', 'webhook', 'system'}
SYSTEM_EVENTS = {'process_started', 'process_stopped', 'usb_inserted', 'battery_low', 'unlocked'}
# Content from other people: runs never auto-approve, whatever the global level.
EXTERNAL_TRIGGERS = {'gmail', 'webhook'}


def validate_trigger(trigger, previous=None):
    """Normalize an event trigger; raises ValueError with a user-facing message."""
    import os
    import secrets
    if not isinstance(trigger, dict) or trigger.get('type') not in TRIGGER_TYPES:
        raise ValueError('Choose a trigger type: folder, gmail, webhook or system')
    kind = trigger['type']
    cooldown = trigger.get('cooldown_seconds', 60)
    if type(cooldown) is not int or not 0 <= cooldown <= 86400:
        raise ValueError('cooldown_seconds must be an integer from 0 to 86400')
    result = {'type': kind, 'cooldown_seconds': cooldown}
    if kind == 'folder':
        path = os.path.expandvars(os.path.expanduser(str(trigger.get('path') or '').strip()))
        if not path or not os.path.isdir(path):
            raise ValueError('Folder trigger needs an existing folder path')
        pattern = str(trigger.get('pattern') or '*').strip() or '*'
        if len(pattern) > 200 or os.sep in pattern or '/' in pattern:
            raise ValueError('Folder pattern must be a file-name pattern such as *.pdf')
        result.update(path=os.path.abspath(path), pattern=pattern, recursive=bool(trigger.get('recursive', False)))
    elif kind == 'gmail':
        query = str(trigger.get('query') or '').strip()
        minutes = trigger.get('minutes', 5)
        if not query or len(query) > 500:
            raise ValueError('Gmail trigger needs a search query, e.g. "from:boss is:unread"')
        if type(minutes) is not int or not 1 <= minutes <= 1440:
            raise ValueError('Gmail check interval must be 1 to 1440 minutes')
        result.update(query=query, minutes=minutes)
    elif kind == 'webhook':
        old = (previous or {}).get('secret') if (previous or {}).get('type') == 'webhook' else None
        result['secret'] = old or secrets.token_urlsafe(24)
    else:
        event = trigger.get('event')
        if event not in SYSTEM_EVENTS:
            raise ValueError('System trigger event must be one of: ' + ', '.join(sorted(SYSTEM_EVENTS)))
        result['event'] = event
        if event in {'process_started', 'process_stopped'}:
            process = str(trigger.get('process') or '').strip().lower()
            if not process or len(process) > 260 or '/' in process or '\\' in process:
                raise ValueError('Process triggers need a process name such as notepad.exe')
            result['process'] = process if os.name != 'nt' or process.endswith('.exe') else process + '.exe'
        if event == 'battery_low':
            threshold = trigger.get('threshold', 20)
            if type(threshold) is not int or not 1 <= threshold <= 99:
                raise ValueError('Battery threshold must be 1 to 99 percent')
            result['threshold'] = threshold
    return result


def next_due(item, after=None):
    if item.get('schedule') == 'event':
        return None  # Fired by App/event_triggers.py, never by the clock.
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
    if item.get('schedule') == 'event':
        item['trigger'] = validate_trigger(item.get('trigger'), (old or {}).get('trigger'))
    else:
        item.pop('trigger', None)
    item['next_due'] = next_due(item)
    item['missed'] = False
    return store.save('routine', item, old['id'] if old else None)


def _redact(value):
    """The model never needs webhook secrets; the desktop UI reads them via mutate()."""
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, dict) and isinstance(value.get('trigger'), dict) and 'secret' in value['trigger']:
        return {**value, 'trigger': {**value['trigger'], 'secret': '(shown in the Routines panel)'}}
    return value


def run(args):
    return json.dumps(_redact(mutate(args)), ensure_ascii=False)
