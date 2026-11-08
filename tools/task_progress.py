"""Task progress is dispatched by the owning core, never a global current task."""
from tools.toolkit_support import schema, prop

SCHEMA = schema('task_progress', 'Declare current task step, pending work and a concise conversation summary (decisions, files, pending work). This does not mark the task complete or verify tool results.', {
    'step': prop(), 'pending': prop('array', items={'type': 'string'}),
    'decisions': prop('array', items={'type': 'string'}),
    'files': prop('array', items={'type': 'string'}),
}, ['step'])


def run(args):
    return 'Error: task_progress requires an owning desktop task.'
