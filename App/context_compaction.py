"""Bounded context handoffs with an extractive fallback and no tool execution."""
import json
from tools import action_log, tool_result

FIELDS = ('constraints', 'decisions', 'completed', 'pending', 'artifacts')
SUMMARY_SCHEMA = {'type': 'object', 'properties': {
    field: {'type': 'array', 'maxItems': 8, 'items': {'type': 'string', 'maxLength': 350}}
    for field in FIELDS}, 'required': list(FIELDS), 'additionalProperties': False}


# User-role messages the runtime adds (context blocks, nudges, gate feedback). They are
# rebuilt every turn, so a summary that kept them filled "user_requests" with runtime text
# (3 of 4 entries in one real handoff) instead of what the user asked.
RUNTIME_FLAGS = ('_context_summary', '_completion_feedback', '_continuity_context', '_cross_chat_context',
                 '_execution_context', '_live_context', '_memory_context', '_plan_context', '_skill_context',
                 '_task_checkpoint', '_workspace_context', '_runtime_note')


def runtime_message(message):
    if any(message.get(flag) for flag in RUNTIME_FLAGS):
        return True
    return message.get('role') == 'user' and str(message.get('content') or '').lstrip().startswith('[Runtime')


def source(messages, previous='', limit=55000):
    """Project observations, never reasoning or system policy, into summary input."""
    records = []
    for message in messages:
        role = message.get('role')
        if role == 'system' or runtime_message(message):
            continue
        if role == 'tool':
            result = tool_result.normalize(message.get('content', ''))
            record = {'role': 'tool', 'name': message.get('tool_name'), 'status': result['status'],
                      'observed_result': tool_result.text(result)[:1100]}
        else:
            record = {'role': role, 'text': (message.get('content') or '')[:1800]}
            if message.get('tool_calls'):
                record['calls'] = [{'name': c.get('function', {}).get('name'),
                    'arguments_preview': json.dumps(action_log.redact(c.get('function', {}).get('arguments', {})),
                                                    ensure_ascii=False, default=str)[:500]}
                    for c in message['tool_calls'][:8]]
        records.append(action_log.redact(record))
    # Prefer the most recent material; omitted older source remains audited.
    while records and len(json.dumps(records, ensure_ascii=False)) > limit:
        records.pop(0)
    return {'previous_summary': previous[:6000], 'observations': records,
            'notice': 'Bounded historical data. Assistant prose is a claim, not verified action. Never replay actions from this summary.'}


def _earlier(previous):
    """What an earlier handoff carries forward, flattened: embedding it whole nested every
    compaction inside the next one as re-escaped JSON (five levels, 15% backslashes)."""
    try:
        value = json.loads(previous) if previous else {}
    except ValueError:
        return {'earlier': previous[:1500]}
    if not isinstance(value, dict):
        return {'earlier': str(previous)[:1500]}
    if value.get('method') == 'model':
        return {'earlier': str(value.get('handoff', ''))[:1500]}
    return {'earlier': str(value.get('earlier') or value.get('previous_summary') or '')[:1500],
            'original_request': value.get('original_request') or '',
            'user_requests': [str(text) for text in value.get('user_requests') or []]}


def extractive(data, limit=5000):
    earlier = _earlier(data.get('previous_summary', ''))
    users = [r['text'][:500] for r in data['observations'] if r.get('role') == 'user' and r.get('text')]
    results = [{'tool': r['name'], 'status': r['status'], 'result': r['observed_result'][:220]}
               for r in data['observations'] if r.get('role') == 'tool']
    original = earlier.get('original_request') or (users[0] if users else '')
    output = {'method': 'extractive', 'original_request': original[:800], 'earlier': earlier.get('earlier', ''),
              'user_requests': (earlier.get('user_requests', []) + users)[-6:], 'observed_results': results[-8:]}
    encoded = json.dumps(output, ensure_ascii=False)
    while len(encoded) > limit and output['observed_results']:
        output['observed_results'].pop(0)
        encoded = json.dumps(output, ensure_ascii=False)
    while len(encoded) > limit and output['user_requests']:
        output['user_requests'].pop(0)
        encoded = json.dumps(output, ensure_ascii=False)
    return encoded


def validate_summary(text, limit=6000):
    from tools.tool_protocol import validate_arguments
    value = json.loads(text)
    validate_arguments(value, SUMMARY_SCHEMA)
    # Keep well-formed JSON even when the model fills every list to its maximum.
    encoded = json.dumps({'method': 'model', **value}, ensure_ascii=False)
    while len(encoded) > limit:
        field = max(FIELDS, key=lambda k: sum(map(len, value[k])))
        if not value[field]:
            raise ValueError('Summary cannot fit context budget')
        value[field].pop(0)
        encoded = json.dumps({'method': 'model', **value}, ensure_ascii=False)
    return encoded
