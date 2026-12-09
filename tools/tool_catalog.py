"""Expose full tool schemas only after the model requests them."""
import copy
import json
import re

DEFAULT_TOOLS = frozenset({'execute_code', 'file_ops', 'interactive_menu', 'skills'})
# Preloaded while a project or terminal working folder is active: coding turns
# need them at once, and loading one mid-conversation changes the tool header
# that templates render before the history, so llama.cpp rereads everything.
# process_session (polling a backgrounded command) and the task tools were loaded mid-run
# 17 times in real sessions, each a full re-read of ~70 s at 90K tokens; ~950 tokens of
# schema per request is cheaper.
WORKSPACE_TOOLS = frozenset({'run_command', 'run_tests', 'update_plan', 'process_session',
                             'task_checkpoint', 'task_progress'})

SCHEMA = {'type': 'function', 'function': {
    'name': 'load_tools',
    'description': ('First call load_tools with no arguments: {}. It returns the available tool options '
                    'with exact names and descriptions. Read those options, choose the tools needed for '
                    'your next step, then call load_tools again with {"names":["chosen_name"]}, copying '
                    'names from the returned options. Only your selected schemas become available on '
                    'the next model request; then execute those tools using their schemas. '
                    'You make the selection yourself; do not ask the user to choose. '
                    'Loading never executes tools. Already supplied tools can be called directly.'),
    'parameters': {'type': 'object', 'properties': {
        'names': {'type': 'array', 'items': {'type': 'string'}, 'minItems': 1,
                  'maxItems': 16, 'uniqueItems': True,
                  'description': 'After viewing the options, copy the exact names you chose into this array. Omit on the initial call to list options.'},
        'query': {'type': 'string', 'minLength': 1, 'maxLength': 300,
                  'description': 'Alternative to names: a focused capability to search for, e.g. "search the web". Omit when names is supplied.'},
        'limit': {'type': 'integer', 'minimum': 1, 'maximum': 8, 'default': 3,
                  'description': 'Maximum matching tools to load when using query (default 3).'}},
        'oneOf': [{'maxProperties': 0}, {'required': ['names']}, {'required': ['query']}],
        'additionalProperties': False}}}


def select(schemas, names):
    available = {item['function']['name'] for item in schemas}
    if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
        raise ValueError('names must be a nonempty list of tool names')
    missing = set(names) - available
    if missing:
        raise ValueError('Unavailable tools: ' + ', '.join(sorted(missing)))
    return set(names)


def resolve(schemas, args):
    """Deterministic local discovery; never loads definitions outside this scope."""
    if ('names' in args) == ('query' in args):
        raise ValueError('Choose which tools to load. Supply exactly one of names or query, for example {"names":["file_ops"]}. This does not load all tools.')
    if 'names' in args:
        return select(schemas, args['names'])
    query = args.get('query')
    if not isinstance(query, str) or not query.strip() or len(query) > 300:
        raise ValueError('query must contain 1..300 characters.')
    limit = args.get('limit', 3)
    if type(limit) is not int or not 1 <= limit <= 8:
        raise ValueError('limit must be between 1 and 8.')
    terms = set(re.findall(r'\w+', query.casefold()))
    stop = {'a', 'an', 'the', 'to', 'for', 'and', 'with', 'tools', 'tool', 'i', 'need'}
    terms -= stop
    matches = []
    for schema in schemas:
        fn = schema['function']
        if fn['name'] == 'load_tools':
            continue
        name = fn['name'].casefold()
        words = set(re.findall(r'\w+', name.replace('_', ' ')))
        description = set(re.findall(r'\w+', fn.get('description', '').casefold()))
        score = sum(8 if term == name else 4 if term in words else 1 if term in description else 0
                    for term in terms)
        if score:
            matches.append((-score, fn['name']))
    if not matches:
        raise ValueError('No tools matched this query. Use names from the supplied catalog or a different query.')
    return {name for _, name in sorted(matches)[:limit]}


def options(schemas, loaded=()):
    """List scoped choices without activating or executing any tool."""
    loaded=set(loaded) | DEFAULT_TOOLS
    return {'available_tools': [
        {'name': item['function']['name'], 'description': _discovery_description(item['function'].get('description','')),
         'loaded': item['function']['name'] in loaded}
        for item in schemas if item['function']['name'] != 'load_tools'],
        'next_step': 'Choose the tools you need from available_tools, then call load_tools with {"names":["chosen_name"]}. Copy exact names from these options. Tools marked loaded can be called directly.'}


def _discovery_description(description):
    """Options summarize capabilities; loading still supplies the full schema."""
    if len(description) <= 180:
        return description
    return description[:177].rsplit(' ', 1)[0] + '...'


def schemas_for_request(schemas, loaded):
    """Keep small/restricted toolkits intact and never mutate registry schemas."""
    if len(schemas) <= 8:
        return schemas
    selected = []
    loader = copy.deepcopy(SCHEMA)
    for item in schemas:
        function = item['function']
        name = function['name']
        if name == 'load_tools':
            continue
        if name in loaded or name in DEFAULT_TOOLS or name in {'concluir_tarefa_autonoma', 'request_access'}:
            selected.append(item)
    return [loader, *selected]


def run(args):
    # The owning core activates these names for its conversation only.
    from tools.registry import TOOLS
    if not args:return json.dumps(options(TOOLS))
    return json.dumps({'loaded': sorted(resolve(TOOLS, args)),
                       'next_step': 'Call the loaded tools using their supplied schemas.'})
