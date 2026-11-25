"""Offline benchmark: how much of each model request llama.cpp must re-read.

llama-server reuses the longest common token prefix of consecutive requests on
its single slot. Models with sliding-window or recurrent memory (Gemma 4, Qwen
hybrids) cannot rewind to an earlier point cheaply, so any edit in the middle of
the prompt costs a re-read of everything after it (~10 s per 12k tokens on the
reference GPU, see tools/llamacpp_backend/prompt_cache.py).

This script drives a real VernaCore through a scripted multi-turn desktop-style
session (tool rounds, plan updates, @tool mentions) with no model and no
network. It renders every request exactly as the core sends it (merged system
message, transient data placement) and reports, per request, how many
characters fall after the first difference from the previous request.

    python experiments/prompt_reuse_bench.py [--json]

Lower "re-read" is better; "appended" is the unavoidable new content.
"""
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _render(messages, tools):
    # A stable textual stand-in for the chat template: role order and content.
    parts = []
    for message in messages:
        body = {k: v for k, v in message.items() if not k.startswith('_')}
        parts.append(json.dumps(body, ensure_ascii=False, sort_keys=True, default=str))
    return json.dumps(tools or [], sort_keys=True) + '\n' + '\n'.join(parts)


def _common_prefix(a, b):
    limit = min(len(a), len(b))
    low, high = 0, limit
    while low < high:  # binary search on equal prefixes
        mid = (low + high + 1) // 2
        if a[:mid] == b[:mid]:
            low = mid
        else:
            high = mid - 1
    return low


def _call(name, args, call_id):
    return {'role': 'assistant', 'content': '',
            'tool_calls': [{'id': call_id, 'type': 'function', 'function': {'name': name, 'arguments': args}}]}


def simulate():
    """Return one row per model request of the scripted session."""
    with tempfile.TemporaryDirectory(prefix='verna-reuse-') as temp:
        folder = Path(temp)
        os.environ.setdefault('VERNA_INFERENCE_CONFIG', str(folder / 'inference.json'))
        os.environ.setdefault('VERNA_LLAMACPP_CONFIG', str(folder / 'llamacpp.json'))
        from App.harness import merge_system_messages
        from App.prompt_context import messages_for_request
        from App.verna_core import VernaCore
        from tools.llamacpp_backend import factory
        factory._config = None
        files = []
        for index in range(4):
            path = folder / f'module_{index}.py'
            path.write_text(('def f%d(x):\n    return x * %d\n' % (index, index)) * 60, encoding='utf-8')
            files.append(str(path))
        plan = lambda done: {'plan': [{'step': f'Step {i}', 'status': 'completed' if i < done else
                                       'in_progress' if i == done else 'pending'} for i in range(4)]}
        # Each turn: user text, then scripted assistant replies (tool calls or final text).
        turns = [
            ('Review module_0 and module_1 with file_ops and summarise them.', [
                _call('update_plan', plan(0), 'p1'),
                _call('file_ops', {'action': 'read', 'path': files[0]}, 'r1'),
                _call('update_plan', plan(1), 'p2'),
                _call('file_ops', {'action': 'read', 'path': files[1]}, 'r2'),
                _call('update_plan', plan(2), 'p3'),
                'Both modules multiply their argument by a constant.',
            ]),
            ('Now @calculate 12*7 and read module_2.', [
                _call('calculate', {'expression': '12*7'}, 'c1'),
                _call('file_ops', {'action': 'read', 'path': files[2]}, 'r3'),
                '84, and module_2 follows the same pattern.',
            ]),
            ('Thanks. Read module_3 too.', [
                _call('update_plan', plan(0), 'p4'),
                _call('file_ops', {'action': 'read', 'path': files[3]}, 'r4'),
                _call('update_plan', plan(4), 'p5'),
                'Same pattern again.',
            ]),
        ]
        core = VernaCore(None, persistir=False)
        requests = []
        script = []

        def fake_model(payload, timeout):
            wire = merge_system_messages(messages_for_request(payload['messages'], core._mensagem_tarefa))
            requests.append((_render(wire, payload.get('tools')),
                             sorted(t['function']['name'] for t in payload.get('tools') or [])))
            reply = script.pop(0)
            if isinstance(reply, str):
                return {'message': {'role': 'assistant', 'content': reply}, 'done_reason': 'stop'}
            return {'message': json.loads(json.dumps(reply)), 'done_reason': 'stop'}

        with patch.object(core, '_consultar_com_recuperacao', side_effect=fake_model):
            for number, (text, replies) in enumerate(turns, 1):
                script[:] = replies
                core._desktop_task_id = f'task-{number}'
                core.enviar_mensagem(text)
                core._desktop_task_id = None

    rows, previous, previous_tools = [], '', None
    for index, (current, tools) in enumerate(requests):
        common = _common_prefix(previous, current)
        appended = max(0, len(current) - len(previous)) if common == len(previous) else 0
        rows.append({'request': index + 1, 'chars': len(current), 'common_prefix': common,
                     're_read': len(current) - common, 'avoidable': len(current) - common - appended,
                     # Tool definitions render before the conversation, so loading one
                     # re-reads the prompt by design (once per tool per conversation).
                     'tools_changed': previous_tools is not None and tools != previous_tools})
        previous, previous_tools = current, tools
    return rows


def run(report_json=False):
    rows = simulate()
    total = sum(r['chars'] for r in rows)
    reread = sum(r['re_read'] for r in rows[1:])
    avoidable = sum(r['avoidable'] for r in rows[1:])
    summary = {'requests': len(rows), 'total_chars': total, 're_read_after_first': reread,
               'avoidable_re_read': avoidable}
    if report_json:
        print(json.dumps({'summary': summary, 'rows': rows}, indent=2))
    else:
        print(f"{'req':>4} {'chars':>8} {'prefix':>8} {'re-read':>8} {'avoidable':>9}")
        for r in rows:
            note = '  (new tool schema loaded)' if r['tools_changed'] else ''
            print(f"{r['request']:>4} {r['chars']:>8} {r['common_prefix']:>8} {r['re_read']:>8} {r['avoidable']:>9}{note}")
        print(f"\nre-read after first request: {reread} chars; avoidable (prefix broke before the end): {avoidable} chars")
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--json', action='store_true')
    run(parser.parse_args().json)
