"""Read-only exploration subagent: a fresh VernaCore that investigates and returns findings only.

OpenCode's explore agent ("deny everything, then allow read/grep/glob") adapted to one GPU:
the child runs inside the parent's tool call, so nothing competes for the model. What the
child reads stays in the child's history; the parent receives a bounded answer instead of
every file, which is what makes a small local context window last.

Containment, three layers deep:
  * tool allowlist: file_ops, repo_map, read_pdf, load_tools and run_command for argv probes
    only (no explore: one level deep);
  * permission level read_only: writes, shell text and arbitrary commands are refused without a
    dialog, and confirmations (secret reads) are declined, never shown to the user;
  * execution scope capabilities {'read'}: tools.capabilities.check refuses anything that
    needs write, execute or network before dispatch.

The child's model requests carry agent_id 'explore' under the parent's conversation, so the
llama.cpp prompt cache snapshots it as '<conversation>~explore' and restores the parent's KV
afterwards (tools/llamacpp_backend/prompt_cache.py). If the child read anything untrusted,
the parent becomes tainted too: its findings could carry that content.
"""
import os

from tools import execution_control as execution
from tools import permissions, tool_result
from tools.explore import MAX_FINDINGS

CHILD_TOOLS = frozenset({'file_ops', 'repo_map', 'read_pdf', 'load_tools', 'run_command'})
# run_command is preloaded too: the child may only run argv read-only probes (git log, wc).
PRELOADED = ('repo_map', 'run_command')  # in the child's first header, so it never changes mid-run
AGENT_ID = 'explore'
TIMEOUT = 900  # seconds; the parent's own deadline still applies
MAX_STEPS_REPORTED = 40

PROMPT = (
    '[Exploration subagent] Another conversation delegated this read-only investigation to you. '
    'You cannot edit files, run commands, use the web or ask anyone, and you do not see that '
    'conversation. Investigate with repo_map for an outline (focus=[...] narrows it), then file_ops: '
    'grep/glob to locate, read with paths=[...] to read several files in one round. '
    'Then answer with findings only: file paths with line numbers, what each part does, and what '
    'you could not determine. Plain, factual, at most 600 words in short sections that each name '
    'the exact path or symbol; no personality, no plan. For history use run_command with argv only '
    '(git log, git status, git show, wc).\n\n'
    'Start folder: {folder}\n\nTask: {task}'
)


def _short(path, folder):
    """A path relative to the working folder when it is inside it (fewer tokens for the parent)."""
    path = str(path)
    try:
        relative = os.path.relpath(path, folder)
    except ValueError:  # another drive
        return path
    return path if relative.startswith('..') else relative.replace('\\', '/')


def _step(name, args, folder):
    if not isinstance(args, dict):
        return name
    target = args.get('path')
    target = _short(target, folder) if target else ', '.join(list(map(str, args.get('paths') or []))[:3])
    return ' '.join(str(part) for part in (name, args.get('action'), target) if part)[:160]


def run(parent, args):
    """Run one exploration for ``parent`` (a VernaCore); the tool result for the parent."""
    from App.verna_core import VernaCore
    task = str(args.get('task') or '').strip()
    if not task:
        return tool_result.dumps('explore needs a task.', 'error')
    folder = str(args.get('path') or parent._working_folder())
    steps, failures = [], []

    def on_start(name, call_args):
        steps.append(_step(name, call_args, folder))

    def on_result(name, raw):
        result = tool_result.normalize(raw)
        if not result.get('ok'):
            failures.append(f"{name}: {result.get('status')}")

    scope = execution.ExecutionControl(timeout=TIMEOUT, parent=execution.current())
    scope.allowed_capabilities = frozenset({'read'})
    # argv-only read-only probes (git log, git status, wc) pass capabilities; shell text
    # and anything mutating stay refused. The child is built inside this scope so its own
    # turn scope inherits the opt-in.
    scope.readonly_commands = True
    stopped = None
    child = None
    try:
        with execution.scope(scope):
            child = VernaCore(None, persistir=False, nivel_thinking=parent.nivel_thinking,
                              on_tool_start=on_start, on_tool_result=on_result,
                              confirm=lambda *_: False, tool_allowlist=CHILD_TOOLS,
                              permission_level=permissions.READ_ONLY)
            child._agent_id = AGENT_ID
            child._action_conversation_id = parent._action_conversation_id
            child._project_folder = parent._project_folder
            child._session_folder = parent._session_folder
            child._loaded_tools.update(PRELOADED)
            answer = child.enviar_mensagem(PROMPT.format(folder=folder, task=task))
    except execution.OperationStopped as exc:
        execution.check()  # The parent's own cancellation or deadline still ends the parent's turn.
        answer, stopped = '', exc.status  # Only the exploration's own limit ran out.
    finally:
        if child is not None and child._tainted:
            parent._tainted = True  # Untrusted text the child read can reach the parent through its answer.
    status = stopped or (getattr(child, '_turn_outcome', None) or {}).get('status') or 'completed'
    answer = str(answer or '').strip()
    data = {'findings': answer[:MAX_FINDINGS], 'status': status, 'tool_calls': len(steps),
            'steps': steps[:MAX_STEPS_REPORTED]}
    if len(answer) > MAX_FINDINGS:
        data['findings_truncated'] = True
    if failures:
        data['failed_calls'] = failures[:10]
    if status == 'completed':
        return tool_result.dumps(data, 'ok')
    data['error'] = ('The exploration stopped before it finished (' + status + '); its findings may be '
                     'partial. Narrow the task or read the files yourself.')
    return tool_result.dumps(data, 'cancelled' if status == 'cancelled' else 'incomplete')
