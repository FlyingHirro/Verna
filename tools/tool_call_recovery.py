"""Undo one known native tool-call parse fault before a call is dispatched.

Models that emit the XML call format (``<parameter=name>\\nvalue\\n</parameter>``)
sometimes leave a parameter unclosed. The server's parser then folds every later
``<parameter=…>`` block into that one value, e.g. ``{"action": "<parameter=path>\\nC:\\a.js"}``.
This splits those blocks back into the arguments the model actually wrote. It
never invents a value: a split only happens on a tag that starts a line, names a
property of the tool's schema, and is not already an argument of the call.
"""
import json
import re

_LEAKED_TAG = re.compile(r'(?:^|\n)<parameter=([A-Za-z_][\w-]*)>\n?')
_CLOSE_TAG = '</parameter>'


def _properties(parameters):
    found = dict(parameters.get('properties') or {})
    for key in ('anyOf', 'oneOf', 'allOf'):
        for branch in parameters.get(key) or []:
            if isinstance(branch, dict):
                for name, spec in (branch.get('properties') or {}).items():
                    found.setdefault(name, spec)
    return found


def _clean(raw):
    raw = raw.strip('\n')
    if raw.endswith(_CLOSE_TAG):
        raw = raw[:-len(_CLOSE_TAG)].strip('\n')
    return raw


def _typed(raw, spec):
    """Decode non-string fields the way the parser does for well-formed blocks."""
    types = spec.get('type') if isinstance(spec, dict) else None
    types = [types] if isinstance(types, str) else types or []
    if not types or 'string' in types:
        return raw
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def recover_leaked_parameters(arguments, parameters):
    if not isinstance(arguments, dict) or not isinstance(parameters, dict):
        return arguments
    properties = _properties(parameters)
    recovered = dict(arguments)
    for key, value in arguments.items():
        if not isinstance(value, str) or '<parameter=' not in value:
            continue
        tags = []
        for match in _LEAKED_TAG.finditer(value):
            name = match.group(1)
            if name in properties and name not in recovered and name not in {t.group(1) for t in tags}:
                tags.append(match)
        if not tags:
            continue
        head = _clean(value[:tags[0].start()])
        if head:
            recovered[key] = head
        else:
            del recovered[key]
        for index, match in enumerate(tags):
            end = tags[index + 1].start() if index + 1 < len(tags) else len(value)
            name = match.group(1)
            recovered[name] = _typed(_clean(value[match.end():end]), properties[name])
    return recovered


def recover_tool_calls(message, tools):
    """Repair each call in an assistant message in place; True when any changed."""
    schemas = {tool['function']['name']: tool['function'].get('parameters') or {}
               for tool in tools or [] if isinstance(tool, dict) and isinstance(tool.get('function'), dict)}
    changed = False
    for call in (message or {}).get('tool_calls') or []:
        function = call.get('function') if isinstance(call, dict) else None
        if not isinstance(function, dict) or function.get('name') not in schemas:
            continue
        arguments = function.get('arguments')
        recovered = recover_leaked_parameters(arguments, schemas[function['name']])
        if recovered != arguments:
            print(f"[tool protocol] Recovered unclosed <parameter> blocks in {function['name']}: "
                  f"{sorted(arguments)} -> {sorted(recovered)}")
            function['arguments'] = recovered
            changed = True
    return changed
