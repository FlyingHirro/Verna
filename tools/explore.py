"""Read-only exploration subagent; execution is handled by VernaCore (App/explore_agent.py)."""

MAX_TASK = 4000
MAX_FINDINGS = 12000

SCHEMA = {'type': 'function', 'function': {
    'name': 'explore',
    'description': ('Read-only subagent for broad questions that need many reads ("where is X handled and how '
                    'does it flow?"). It investigates the project in its own fresh context with file_ops '
                    '(map/grep/glob/read) and returns only its findings, so the files it read do not fill this '
                    'conversation. It cannot edit, run commands, use the web or ask the user, and it does not '
                    'see this conversation: put everything it needs in task. Skip it for one or two known files.'),
    'parameters': {'type': 'object', 'properties': {
        'task': {'type': 'string', 'minLength': 1, 'maxLength': MAX_TASK,
                 'description': 'The question to answer, with every name, path and constraint it needs.'},
        'path': {'type': 'string', 'description': 'Folder to start in (default: the project or terminal folder).'}},
        'required': ['task'], 'additionalProperties': False}}}


def run(args):
    return 'Error: explore requires an owning conversation.'
