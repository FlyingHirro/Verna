"""Prepare a context copy with a stable history prefix and bounded metadata."""
import copy

from tools import tool_result

# These are runtime-supplied user-role facts, never authoritative system rules.
# Refreshing them near the request avoids invalidating the entire old history.
# Mutable per-turn state, moved just before the current request each turn.
# Retrieved memory/other-chat excerpts are NOT here: they stay where they were
# added, so the history stays an append-only prefix that llama.cpp can reuse.
TURN_DATA = frozenset({'_task_checkpoint', '_plan_context', '_continuity_context',
                       '_context_summary'})


def messages_for_request(messages, current_request=None):
    """Preserve roles, tool groups and the current request without editing history."""
    transient = [m for m in messages if m.get('role') == 'user'
                 and any(m.get(key) for key in TURN_DATA)]
    stable = [m for m in messages if not (m.get('role') == 'user'
              and any(m.get(key) for key in TURN_DATA))]
    anchor = next((i for i, m in enumerate(stable) if m is current_request), None)
    ordered = (stable[:anchor] + transient + stable[anchor:]) if anchor is not None else list(messages)

    # A discovery catalog is needed for the next selection. After the model has
    # acted on it, retain names/status while dropping redundant descriptions.
    last_assistant = max((i for i, m in enumerate(ordered) if m.get('role') == 'assistant'), default=-1)
    result = []
    for i, message in enumerate(ordered):
        if (i < last_assistant and message.get('role') == 'tool'
                and message.get('tool_name') == 'load_tools'):
            outcome = tool_result.normalize(message.get('content', ''))
            data = outcome['data']
            if outcome['ok'] and isinstance(data, dict) and isinstance(data.get('available_tools'), list):
                message = copy.deepcopy(message)
                outcome = copy.deepcopy(outcome)
                outcome['data'] = {**data, 'available_tools': [
                    {key: item[key] for key in ('name', 'loaded') if key in item}
                    for item in data['available_tools'] if isinstance(item, dict)],
                    'next_step': 'Earlier discovery metadata; call load_tools with {} for current descriptions.'}
                message['content'] = tool_result.dumps(outcome)
        result.append(message)
    return result
