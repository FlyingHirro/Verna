"""Conversation-owned task plans; execution is handled by VernaCore."""
import copy

SCHEMA = {'type': 'function', 'function': {
    'name': 'update_plan',
    'description': ('Record or revise a short plan for a substantial task. Supply the whole plan, '
                    'mark finished steps completed and the ones under way in_progress (independent steps may run '
                    'together). Send it in the same response as the work it describes. Plans survive '
                    'context compaction and explicit task continuation; persistent chats also retain '
                    'task checkpoints across restart. Progress is not verification; finish '
                    'pending steps or explain an incomplete result before ending the task.'),
    'parameters': {'type': 'object', 'properties': {
        'outputs': {'type': 'array', 'maxItems': 256,
                    'description': 'Expected output files relative to the project. Add before work. Omitting them later does not remove obligations.',
                    'items': {'type': 'string', 'minLength': 1, 'maxLength': 900}},
        'explanation': {'type': 'string', 'maxLength': 1000},
        'plan': {'type': 'array', 'minItems': 1, 'maxItems': 12, 'items': {
            'type': 'object', 'properties': {
                'step': {'type': 'string', 'minLength': 1, 'maxLength': 300},
                'status': {'type': 'string', 'enum': ['pending', 'in_progress', 'completed']}},
            'required': ['step', 'status'], 'additionalProperties': False}}},
        'required': ['plan'], 'additionalProperties': False}}}


def validate(args):
    from tools.tool_protocol import validate_arguments
    validate_arguments(args, SCHEMA['function']['parameters'])
    plan = copy.deepcopy(args['plan'])
    for item in plan:
        item['step'] = item['step'].strip()
        if not item['step']:
            raise ValueError('Plan steps must contain text.')
    if len({item['step'] for item in plan}) != len(plan):
        raise ValueError('Plan steps must be distinct.')
    from pathlib import Path
    result = {'plan': plan, 'explanation': args.get('explanation', '').strip()}
    if 'outputs' in args:
        if any(not name.strip() or Path(name).anchor or '..' in Path(name).parts or '\x00' in name
               for name in args['outputs']):
            raise ValueError('Expected outputs must be relative file paths.')
        result['outputs'] = list(dict.fromkeys(args['outputs']))
    return result


def run(args):
    return 'Error: update_plan requires an owning conversation.'
