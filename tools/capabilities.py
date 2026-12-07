"""Common execution capabilities. Cooperative policy, not an OS sandbox."""
from tools import execution_control

ALL = frozenset({'read', 'write', 'execute', 'network', 'credentials'})
READ = {'read_pdf', 'get_notes', 'list_notes',
        'conversation_history', 'compare_field_across_files', 'system_stats', 'gpu_stats',
        'calculate', 'text_utils', 'time_flow', 'interactive_menu', 'skills', 'load_tools', 'verify_artifact', 'action_history',
        'explore', 'repo_map', 'static_check'}  # explore: its child is held to {'read'} itself (App/explore_agent.py)
NETWORK = {'fetch_page', 'fetch_page_js', 'web_search', 'image_search', 'get_weather', 'stock_history'}

def required(name, args):
    if name in READ:
        return frozenset({'read'})
    if name in NETWORK:
        return frozenset({'read', 'network'})
    if name == 'file_ops':
        return frozenset({'read', 'write'} if args.get('action') in
                         {'write', 'append', 'edit', 'move', 'rename', 'delete', 'mkdir'} else {'read'})
    if name in {'memory', 'routines', 'reminders', 'clipboard'}:
        action = args.get('action', args.get('acao'))
        result = {'read'} if action in {'get', 'list', 'search', 'listar', 'ler'} else {'read', 'write'}
        if name == 'memory':
            result.add('network')  # configured embedding endpoint may be remote
        return frozenset(result)
    if name in {'save_note', 'delete_note', 'write_file', 'task_progress', 'create_chart', 'take_screenshot'}:
        return frozenset({'read', 'write'})
    if name in {'update_plan', 'task_checkpoint'}:
        return frozenset({'read'})  # conversation state only; no external mutation
    if name == 'desktop' and args.get('action') in {'screenshot', 'observe', 'windows', 'elements'}:
        return frozenset({'read'})  # screen content; input actions fall through to ALL
    if name == 'process_session' and args.get('action') == 'poll':
        return frozenset({'read'})
    if name in {'analyze_image', 'analyze_video'}:
        return frozenset({'read', 'network'})
    if name == 'static_check':
        return frozenset({'read'})  # reads source and runs the analyzer itself, never the project
    if name in {'spotify'}:
        return frozenset({'read', 'write', 'network', 'credentials'})
    # Arbitrary execution, browser sessions and unknown/generated tools
    # can exercise every capability. Do not infer safety from their names or AST.
    return ALL

# Programs whose argv-only calls are read-only probes: safe inside a read-only scope
# (App/explore_agent.py) even though the tool itself is arbitrary execution.
READ_ONLY_COMMANDS = {
    'git': frozenset({'log', 'status', 'diff', 'show', 'blame', 'ls-files', 'ls-tree', 'grep', 'rev-parse'}),
    'wc': frozenset(),
    'ps': frozenset(),
}


def readonly_argv_allowed(name, args, level=None):
    """run_command whose argv is only known read-only probes.

    Opted in by a read-only scope (``readonly_commands``) or by the read_only permission
    level. Shell text is never assumed safe: redirection and chains are invisible here.
    """
    if name != 'run_command' or not isinstance(args, dict):
        return False
    if not getattr(execution_control.current(), 'readonly_commands', False) and level != 'read_only':
        return False
    argv = args.get('argv')
    if not isinstance(argv, list) or not argv or not all(isinstance(item, str) and item for item in argv):
        return False
    allowed = READ_ONLY_COMMANDS.get(argv[0])
    if allowed is None:
        return False
    return argv[0] != 'git' or (len(argv) >= 2 and argv[1] in allowed)


def effective_required(name, args, level=None):
    """Capabilities this call truly needs under the current execution control."""
    if readonly_argv_allowed(name, args, level):
        return frozenset({'read'})
    return required(name, args)


def check(name, args):
    control = execution_control.current()
    needed = effective_required(name, args)
    while control is not None:
        allowed = getattr(control, 'allowed_capabilities', ALL)
        missing = needed - allowed
        if missing:
            raise PermissionError('Operation requires unavailable capabilities: ' + ', '.join(sorted(missing)))
        control = control.parent
