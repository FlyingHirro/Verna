> Documento detalhado preservado da organização anterior. Pode conter nomes,
> limites e resultados históricos. O guia mantido para o modelo é
> [VERNA.md](../../VERNA.md); confira o código atual antes de alterar comportamento.

# Harness de execução da Verna

A harness tem três partes:

- `VERNA.md`: instruções operacionais para o modelo, separadas da personalidade.
- `App/harness.py`: carregamento do guia, atualização entre turnos e composição
  de uma única mensagem de sistema, sem promover referências a instruções.
- `App/runtime_harness.py`: controle da vida útil de turnos e inferências, usado
  pelo chat normal, modo autônomo e subagentes.

## Responsabilidades de execução

`RuntimeHarness.run_turn` adquire a trava da conversa, cria o controle de prazo e
cancelamento, limpa o estado transitório do turno anterior e executa a tarefa.
Ao interromper, preserva o contrato existente de resposta parcial ou de entrega
incompleta dos subagentes. Ao sair, fecha o controle, sinaliza os filhos e libera
a trava, inclusive se a configuração do prazo estiver inválida ou ocorrer erro.

O `VernaCore` continua responsável pelo histórico, pelas decisões sobre chamadas,
recuperação limitada de protocolo, validação, confirmações e evidências. Essas
proteções continuam executáveis; o Markdown não as substitui. As primitivas de
cancelamento continuam em `tools/execution_control.py`; seu antigo decorador
encaminha para a implementação da harness por compatibilidade.

## Streaming com interrupção independente de tokens

`RuntimeHarness.stream` abre uma `StreamSession`. Uma thread produtora, com o
contexto de execução herdado, abre o cliente, consome o iterador do SDK e fecha
ambos. A thread do turno recebe chunks por uma fila de no máximo 64 itens. A fila
aplica contrapressão: um consumidor lento não permite acumular a geração inteira.

O consumidor verifica cancelamento/prazo a cada espera de até 50 ms, mesmo se a
conexão não entregar mais tokens. Somente o consumidor encaminha texto/pensamento
à UI e entrega a resposta completa para o processamento de ferramentas. Chunks
em espera depois da interrupção não executam ações. Um erro do transporte chega
ao consumidor depois dos chunks anteriores, sem retry dentro da sessão.

O cliente e seu iterador só são encerrados pela thread proprietária. Fechar o
consumidor sinaliza parada e espera até 200 ms pela limpeza; não tenta fechar um
gerador em execução em outra thread. O monitor do transporte e os timeouts
existentes continuam responsáveis por interromper a conexão efetiva.

Um transporte que ignora cancelamento pode continuar bloqueado até retornar ou
atingir seu timeout. A harness não declara essa conexão encerrada antecipadamente:
a solicitação seguinte aguarda a limpeza da anterior antes de abrir outra.
Essa espera também é cancelável e consome o prazo da nova solicitação. Não há
ferramentas executando na thread produtora. Ferramentas comuns que não cooperam
com cancelamento ainda podem demorar para retornar; não há interrupção forçada
arbitrária de Python nem garantia de rollback de efeitos externos.

## Evidência

`tests/test_runtime_harness.py` reproduz cancelamento e timeout antes do primeiro
token, produtor parado, consumidor lento/fila cheia, encerramento na thread
correta, propagação do contexto, erros sem repetição, espera entre solicitações,
preservação da resposta parcial e ausência de despacho de chamadas tardias.

As suítes existentes cobrem contratos de ferramenta, protocolo nativo/JSON,
histórico, subagentes, prazos e conclusão verificada. Os transportes são simulados;
esses testes não comprovam qualidade de resposta ou desempenho do modelo real.


## Additional runtime controls

- Commands run in owned process trees. On Windows a suspended child is attached
  to a kill-on-close Job Object before it is resumed; descendants are terminated
  even if their parent exits normally. This is lifecycle isolation, not an OS
  filesystem/network sandbox. Existing computer access is retained.
- Repeated identical failures and declined tool calls are blocked within a turn.
  Unresolved failed mutations prevent a completed autonomous result and mark a
  normal answer incomplete. A later successful operation on the same target can
  resolve the failure; external effects still need an appropriate postcondition.
- Verification snapshots cover Python, JavaScript, HTML, CSS and configuration.
  run_tests supports Python unittest and Node tests (JUnit counts and V8 coverage).
  Python tests also record inspected non-Python source files. This measures test
  execution/inspection, not the semantic quality of every assertion.
- verify_artifact binds file checks to SHA256 and invalidates after modifications.
  Supported image/PDF decoding verifies file readability; it is not visual design
  approval. Other outputs need an expected text or hash; deletions are measurable.
- Context pruning keeps a bounded index of audited actions. action_history reads
  actual results from the owning conversation, including after an application
  restart. It never executes an operation again. Finite context remains lossy;
  original user messages and stored action results can be retrieved when needed.
- The prompt identifies the full application directory. Explicit user requests
  can modify App, UI, VERNA.md, skills and native tools through confirmed file_ops.
  Generated tools remain under the create-tool skill. Native code changes need a restart.

## Agent execution and stronger tools

- `update_plan` records a validated, conversation-owned plan in any chat. The
  current plan and active execution directory survive history pruning within the
  task. Explicit continuation restores unfinished work; plans are progress data,
  not evidence. Persistent conversations retain checkpoints across app restart.
  Runtime context supplies the project cwd and the actual Python interpreter for
  agents and non-persistent conversations too.
- Normal chat now allows 40 tool rounds, within the existing task deadline.
  A premature final answer receives up to two completion-repair prompts, allowing
  the model to run missing verification, inspect command results or finish its
  plan. Unresolved work still produces an incomplete result. Autonomous mode
  shares the same completion checks.
- Consecutive known read calls in a model batch run on at most four workers.
  ContextVars carry deadlines and cancellation into each worker. Results retain
  call IDs and original order; audit-state updates are serialized. The harness
  joins the batch before continuing. Compatible commands with declared resource
  scopes can also overlap; ordinary file mutations, browser, loaders and generated
  tools remain sequential. Non-cooperative tools can still delay cancellation.
- Tool discovery accepts exact names or a ranked query within the caller's tool
  restrictions. Direct registry dispatch validates full nested schemas. Subagents
  inherit the parent's loaded definitions and integration allowlist.
- `run_command` supports shell strings and direct argv, cwd, environment, expected
  exit codes and paginated output. `execute_code` shares this execution path.
  Optional early yield returns a turn-owned session for polling, stdin and stop.
  Each stream retains at most one million characters; pages expose offsets and
  explicit output loss. Sessions use pipes by default, or native Windows ConPTY
  with `tty=true`; terminal resize, input and VT output are supported. Sessions
  cannot cross turns or agents. The runtime closes owned sessions on task exit.
- A yielded command retains its declared file-resource lease through cleanup.
  `resources={read:[paths],write:[paths]}` permits disjoint writes and shared reads
  to overlap; unspecified effects retain a wildcard lease. Declarations coordinate
  cooperative tools and do not restrict actual OS access. Browser session state can be
  inspected while a command runs; browser file writes still honor the lease.
  Completion requires observing a terminal result. Failed terminal polls are
  associated with the originating command; an unrelated successful command does
  not erase that failure.
- File edits support atomic batches within one file, diff previews and optional
  SHA-256 preconditions. Text writes preserve existing encoding/BOM and newline
  conventions when editing. Protection against outside writers is optimistic,
  not an OS-wide compare-and-swap. Search pages are bounded and resumable, with
  segment-aware globs, grep context, literal matching and cache exclusions.
- Browser waits support text, disappearance, URL patterns and lifecycle states.
  Stable tab IDs survive tab removal. Bounded diagnostics expose failed requests,
  document status and script errors, with sensitive URL components removed.
  Public WebSockets are forwarded for live SPAs; private endpoints stay blocked.

Behavioral coverage lives in `tests/test_agent_power.py`,
`tests/test_command_sessions.py`, `tests/test_repository_file_tools.py` and
`tests/test_browser_power.py`, alongside the existing regression suites. These
tests cover real subprocesses/files/Chromium; model transports in loop tests are
simulated. Harness reliability alone does not establish model capability parity.

Validation on 2026-11-09: `python -m unittest discover -s tests` passed all 424
tests; `python -m compileall -q App tools tests experiments/harness_power_smoke.py`
passed. The real configured Gemma 4 26B A4B Q4_K_M model also completed the
isolated smoke task with thinking disabled and a 32768-token runtime context:
read a file, recover from a rejected edit argument, commit the edit, run Python
with exit code 0, and verify the produced content. This was one smoke run, not
a comparative capability benchmark. The trace is in
`output/harness-power-smoke.json`; rerun with
`python experiments/harness_power_smoke.py` using the application environment.
Restart the desktop app to load the changed native code and tool schemas.

## Durable tasks and context handoffs

`App/task_checkpoint.py` stores versioned progress in the conversation database
only for a real owning conversation. Checkpoints retain the original request,
corrections, plan, constraints, decisions, pending work, artifact paths, action
IDs, loaded tools, failure uncertainty and outstanding verification hashes. They
are scoped by conversation, project and agent; revisions prevent stale saves and
conversation deletion cascades to its checkpoint. Non-persistent cores keep this
state in memory. Normal chat without task work does not replace a paused task.

An explicit continue resumes unfinished state. For a natural correction, the
model can inspect `task_checkpoint` and adopt the exact saved `task_id` with
`action='resume'`. Neither operation replays tools or grants authority. Saved test
receipts are never trusted after restart: prior changed-file hashes are restored
as obligations and current verification is required. Unexpected exceptions and
cancellation save paused status. Unknown or overflowing verification obligations
stay incomplete instead of being silently cleared.

`App/context_compaction.py` builds bounded factual handoffs before pruning old
protocol groups. During real turns a separate tool-free JSON request summarizes
constraints, decisions, observed completed work, pending work and artifact paths.
Invalid summaries fall back to extracts of actual observations; they never cause
tool execution. Summaries are historical user-role data, not system authority.
Pinned instructions, the current request and active skills remain intact. Under
very tight budgets the full handoff remains available through the checkpoint.

File reads expose short opaque revision references bound to canonical paths and
full SHA-256 values. `expected_revision` avoids copying long hashes; stale,
unknown or expired references require rereading. Full hash preconditions remain
supported. Batch edits accept a default match count with per-edit overrides.
Measured tests of the current source can resolve a redundant failed edit on the
same covered file. Unrelated successful commands still cannot erase failures.

The strict native parser never releases incomplete calls. Malformed/truncated
native tool JSON now triggers a bounded retry of only the unresolved generation
using JSON transport and a larger output budget. Ordinary generation has 2048
output tokens available; the actual response can stop earlier. Errors identify
the offending field and action-specific requirements instead of opaque anyOf
failures. Independent saved-project tasks can be evaluated with
`experiments/harness_task_eval.py --repeats 2`; reports record suite, grader,
harness and model hashes, generation settings, actual traces and postcondition
checks. Development runs and final reports must be distinguished; passing unit
tests alone does not establish task reliability or Codex parity.

`verify_artifact(text_equals=...)` checks exact UTF-8 bytes, including whitespace,
trailing newlines, CRLF and BOM distinctions. Other supplied assertions still
apply, and receipts remain tied to the actual file SHA-256. This complements
substring checks when a deliverable has an exact content contract.

Conversation retrieval now supports exact message IDs, older-message cursors and
character offsets. Long original requests can be recovered beyond the most recent
20 messages; exact-message SQL queries remain scoped to the requested conversation.
Checkpoint excerpts carry explicit truncation/retrieval notices. Pure read-only
side questions retain the saved unfinished task instead of replacing it.

On resume, stored artifact digests are checked against actual current bytes (or
current absence for a deletion), producing fresh runtime receipts. Changed bytes
remain pending. This avoids demanding a repeated write or forgetting a verified
artifact, while source-code changes still require measured test evidence.

Validation of this revision on 2026-11-09: the full suite passed 498 tests;
compilation passed. A subsequent 53-test targeted run also covered short task
references and continuation behavior. Real configured-model task reports are:

- `output/harness-task-eval-reviewed-v2.json`: an explicitly labeled offline
  regrade of the original six real runs, preserving original grades; 3/6 passed.
- `output/harness-task-eval-recovery.json`: fresh real inference, two coding
  repairs and two continuation cases; both coding repairs passed, while both
  continuation cases failed strict acceptance checks (2/4 tasks overall).
- `output/harness-task-eval-continuity.json`: two fresh continuation runs after
  checkpoint/evidence fixes. Both preserved the sentinel, paused/resumed, verified
  artifacts, completed their plans and finished normally. Both still failed the
  exact-content checks because the model omitted requested final newlines:
  16/20 checks, 0/2 complete tasks. These failures are retained as failures.

These reports use different harness revisions and some different time budgets;
they are development evidence, not a controlled score comparison with Codex or
another model. The infrastructure gaps have concrete implementations and tests;
the local model's exact instruction adherence remains a demonstrated limitation.

Command output delivery now defaults to 32000 characters per response (maximum
64000), shared dynamically between stdout and stderr. An empty stream no longer
reserves half the budget. The default live-history budget is 64000 characters;
old history is pruned before considering a cut to the newest tool output.
Terminal context copies retain stdout/stderr, session identity, exit status and
explicit continuation offsets. If context pressure trims a delivered page,
`next_call` points to the first character the model has not seen, rather than
the end of the original page. No language or command switch is needed to recover
it. Full process output retention remains bounded at one million characters per
stream; this is pagination and context management, not unlimited context.
