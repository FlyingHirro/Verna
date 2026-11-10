"""Expose full tool schemas only after the model requests them."""
import copy
import json
import re

SCHEMA = {'type': 'function', 'function': {
    'name': 'load_tools',
    'description': 'Load tools by exact names or search with a short query describing the capability you need. Their full schemas become available on the next model request. This only loads definitions; it does not execute the selected tools.',
    'parameters': {'type': 'object', 'properties': {
        'names': {'type': 'array', 'items': {'type': 'string'}, 'minItems': 1,
                  'maxItems': 16, 'description': 'Exact tool names from the catalog.'},
        'query': {'type': 'string', 'minLength': 1, 'maxLength': 300,
                  'description': 'Search tool names and descriptions; supply names or query.'},
        'limit': {'type': 'integer', 'minimum': 1, 'maximum': 8}},
        'anyOf': [{'required': ['names']}, {'required': ['query']}],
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
        raise ValueError('Supply exactly one of names or query.')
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


def schemas_for_request(schemas, loaded):
    """Keep small/restricted toolkits intact and never mutate registry schemas."""
    if len(schemas) <= 8:
        return schemas
    catalog = []
    selected = []
    loader = copy.deepcopy(SCHEMA)
    for item in schemas:
        function = item['function']
        name = function['name']
        if name == 'load_tools':
            continue
        if name in loaded or name == 'concluir_tarefa_autonoma':
            selected.append(item)
        else:
            description = ' '.join(function.get('description', '').split())
            catalog.append(name + ': ' + description[:110])
    loader['function']['description'] += '\nAvailable tools:\n' + '\n'.join(catalog)
    return [loader, *selected]


def run(args):
    # The owning core activates these names for its conversation only.
    from tools.registry import TOOLS
    return json.dumps({'loaded': sorted(resolve(TOOLS, args)),
                       'next_step': 'Call the loaded tools using their supplied schemas.'})
