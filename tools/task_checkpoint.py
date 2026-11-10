"""Task progress metadata, executed by the owning VernaCore."""
from tools.toolkit_support import schema, prop

FIELDS = {
    'constraints': prop('array', items={'type': 'string', 'minLength': 1, 'maxLength': 800}, maxItems=24),
    'decisions': prop('array', items={'type': 'string', 'minLength': 1, 'maxLength': 800}, maxItems=24),
    'pending': prop('array', items={'type': 'string', 'minLength': 1, 'maxLength': 800}, maxItems=24),
    'artifacts': prop('array', items={'type': 'string', 'minLength': 1, 'maxLength': 1000}, maxItems=40),
}
SCHEMA = schema('task_checkpoint',
    'Read or update the current task checkpoint (constraints, decisions, pending work and artifact paths). '
    'Read may return an unfinished previous task for inspection; it does not resume or replay actions. '
    'After reading, use resume with that exact task_id to adopt its saved original goal and progress '
    'when the current user message continues or corrects that task. Resume only restores context; '
    'it never executes actions, grants permission or bypasses current verification. '
    'Updates replace the supplied lists and do not verify work, change permissions or mark completion. '
    'Use discard to forget the saved checkpoint for this conversation/project.', {
        'action': prop(enum=['read', 'update', 'resume', 'discard']),
        'task_id': prop(minLength=1, maxLength=100,
                        description='Required for resume; optional identity guard for other actions. Copy the exact task_id from read.'), **FIELDS,
    }, ['action'])
SCHEMA['function']['parameters']['additionalProperties'] = False
SCHEMA['function']['parameters']['anyOf'] = [
    {'properties': {'action': {'enum': ['resume']}}, 'required': ['task_id']},
    {'properties': {'action': {'enum': ['read', 'update', 'discard']}}},
]


def validate_operation(args):
    from tools.tool_protocol import validate_arguments
    validate_arguments(args, SCHEMA['function']['parameters'])
    if args['action'] == 'resume':
        if set(args) - {'action', 'task_id'}:
            raise ValueError('resume accepts only action and the exact saved task_id.')
        if not args['task_id'].strip():
            raise ValueError('resume requires a nonempty task_id from read.')
    if 'task_id' in args and not args['task_id'].strip():
        raise ValueError('task_id must be an exact nonempty ID from read.')
    if args['action'] in {'read', 'discard'} and set(args) - {'action', 'task_id'}:
        raise ValueError('read/discard accept action and an optional exact task_id.')
    return args


def validate_update(args):
    validate_operation(args)
    if args['action'] != 'update':
        raise ValueError('Use action=update to record task state.')
    update = {key: value for key, value in args.items() if key in FIELDS}
    if not update:
        raise ValueError('Supply constraints, decisions, pending or artifacts to update.')
    return update


def run(args):
    return 'Error: task_checkpoint requires an owning conversation.'
