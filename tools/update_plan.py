"""Conversation-owned task plans; execution is handled by VernaCore."""
import copy

SCHEMA = {'type': 'function', 'function': {
    'name': 'update_plan',
    'description': ('Record or revise a short plan for a substantial task. Supply the whole plan, '
                    'mark finished steps completed and at most one step in_progress. Plans survive '
                    'context compaction and explicit task continuation; persistent chats also retain '
                    'task checkpoints across restart. Progress is not verification; finish '
                    'pending steps or explain an incomplete result before ending the task.'),
    'parameters': {'type': 'object', 'properties': {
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
    if sum(item['status'] == 'in_progress' for item in plan) > 1:
        raise ValueError('Only one plan step may be in_progress.')
    return {'plan': plan, 'explanation': args.get('explanation', '').strip()}


def run(args):
    return 'Error: update_plan requires an owning conversation.'
