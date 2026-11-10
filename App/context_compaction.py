"""Bounded context handoffs with an extractive fallback and no tool execution."""
import json
from tools import action_log, tool_result

FIELDS = ('constraints', 'decisions', 'completed', 'pending', 'artifacts')
SUMMARY_SCHEMA = {'type': 'object', 'properties': {
    field: {'type': 'array', 'maxItems': 8, 'items': {'type': 'string', 'maxLength': 350}}
    for field in FIELDS}, 'required': list(FIELDS), 'additionalProperties': False}


def source(messages, previous='', limit=18000):
    """Project observations, never reasoning or system policy, into summary input."""
    records = []
    for message in messages:
        role = message.get('role')
        if role == 'system' or message.get('_context_summary'):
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


def extractive(data, limit=5000):
    previous = data.get('previous_summary', '')[:1500]
    users = [r['text'][:500] for r in data['observations'] if r.get('role') == 'user' and r.get('text')]
    results = [{'tool': r['name'], 'status': r['status'], 'result': r['observed_result'][:220]}
               for r in data['observations'] if r.get('role') == 'tool']
    output = {'method': 'extractive', 'previous_summary': previous,
              'user_requests': users[-6:], 'observed_results': results[-8:]}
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
