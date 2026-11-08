from tools.toolkit_support import schema, prop

SCHEMA = schema("agent_team", "Spawn general subagents with the same model, context snapshot and tools. Threads run concurrently; use send/receive for a shared message bus, status/wait for results, cancel to stop. Agent IDs are returned by spawn; parent ID is parent. Limits: 4 active agents, nesting depth 2, 32 agents per conversation.", {
    "action": prop(enum=["spawn", "status", "wait", "send", "receive", "cancel"]),
    "tasks": prop("array", items={"type": "string"}, minItems=1, maxItems=4),
    "agent_id": prop(), "message": prop(), "timeout": prop("number", maximum=60),
}, ["action"])


def run(args):
    return "Error: agent_team requires an active VernaCore context"
