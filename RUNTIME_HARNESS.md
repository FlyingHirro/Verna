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
