> Documento detalhado preservado da organização anterior. Pode conter nomes,
> limites e resultados históricos. O guia mantido para o modelo é
> [VERNA.md](../../VERNA.md); confira o código atual antes de alterar comportamento.

# Interrupção de respostas

Use **Interromper** ou **Ctrl+S** durante a geração, no chat normal ou no modo
autônomo. O texto visível recebido é salvo como resposta parcial, marcado como
interrompido, e enviado no contexto do pedido seguinte. Peça “continue” para
prosseguir. A interrupção não desfaz ações já executadas.

O campo de entrada permanece disponível para rascunhar o próximo pedido. O envio
aguarda a tarefa atual terminar. Ctrl+C continua disponível para copiar texto.

Chamadas incompletas recebidas durante o stream são descartadas. Num lote já
aceito, os resultados concluídos permanecem no histórico e cada chamada ainda
não executada recebe um resultado de cancelamento, evitando chamadas órfãs e
reexecução automática. O mecanismo existente de cancelamento cooperativo e
fechamento do transporte continua responsável por interromper operações ativas;
ferramentas que não cooperam podem demorar para retornar.

A harness em `App/runtime_harness.py` recebe os chunks por fila limitada e
verifica a interrupção mesmo sem novos tokens. A geração seguinte aguarda o
encerramento efetivo do transporte anterior. Veja [RUNTIME_HARNESS.md](RUNTIME_HARNESS.md).

O indicador `ctx usado/limite | percentual` usa a soma de `prompt_eval_count` e
`eval_count` retornados pelo servidor na última geração concluída. O denominador
é o `num_ctx` enviado nessa solicitação. Uma geração interrompida sem contagens
finais mantém a medição anterior. Não há estimativa apresentada como medição.
As regras existentes de redução do histórico ao atingir o orçamento continuam
valendo; parar uma resposta não limpa a conversa.

## Adaptação da referência reesk.md

Foram aproveitados: interrupção com histórico parcial, Ctrl+S, entrada persistente,
contagem real de contexto, descarte de chamadas incompletas e processamento de
conteúdo/chamadas presentes no chunk final. A Verna mantém sua interface web,
registro de ferramentas, projetos, tarefas e configuração de modelos existentes.
Não incorpora as regras de layout específicas de Textual nem muda para uma TUI.

O caminho de texto simples do streaming agora encaminha diretamente os deltas,
evitando varrer a resposta acumulada com regex e recortes a cada token. Conteúdo
com tags de controle ou envelopes JSON continua pelo filtro completo.

## Validação

- `tests/test_response_interruption.py`: persistência do parcial, continuação,
  descarte de JSON/chamadas incompletas, cancelamento entre ferramentas e chunk final.
- `tests/test_frontend_quality.py`: botão, Ctrl+S, rascunho, medição de contexto,
  eventos atrasados e regressões da interface em Chromium.
- `tests/test_runtime_quality.py` e `tests/test_inference_recovery.py`: contratos do
  runtime, streaming, cancelamento e recuperação do protocolo.

Os testes usam transporte simulado e banco isolado. Não constituem validação
interativa com o modelo local. Reinicie a Verna para carregar as alterações.
