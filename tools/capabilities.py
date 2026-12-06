"""Common execution capabilities. Cooperative policy, not an OS sandbox."""
from tools import execution_control

ALL = frozenset({'read', 'write', 'execute', 'network', 'credentials'})
READ = {'read_pdf', 'get_notes', 'list_notes',
        'conversation_history', 'compare_field_across_files', 'system_stats', 'gpu_stats',
        'calculate', 'text_utils', 'time_flow', 'interactive_menu', 'skills', 'load_tools', 'verify_artifact', 'action_history',
        'explore', 'repo_map'}  # explore: its child is held to {'read'} itself (App/explore_agent.py)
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
    if name in {'spotify'}:
        return frozenset({'read', 'write', 'network', 'credentials'})
    # Arbitrary execution, browser sessions and unknown/generated tools
    # can exercise every capability. Do not infer safety from their names or AST.
    return ALL

def check(name, args):
    control = execution_control.current()
    needed = required(name, args)
    while control is not None:
        allowed = getattr(control, 'allowed_capabilities', ALL)
        missing = needed - allowed
        if missing:
            raise PermissionError('Operation requires unavailable capabilities: ' + ', '.join(sorted(missing)))
        control = control.parent
