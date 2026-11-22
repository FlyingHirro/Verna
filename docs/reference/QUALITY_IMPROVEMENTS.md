> Documento detalhado preservado da organização anterior. Pode conter nomes,
> limites e resultados históricos. O guia mantido para o modelo é
> [VERNA.md](../../VERNA.md); confira o código atual antes de alterar comportamento.

# Correções de confiabilidade — 25/10/2026
## Inicialização e aparência — 03/11/2026
## Revisão GUANGY e execução Blender — segunda rodada de 25/10
A revisão desta rodada partiu de 64 testes aprovados. As mudanças adicionais
foram verificadas em grupos e a suíte integrada passou com **85 testes** em
28,110 s. `compileall` e `pip check` passaram. Evidências em
`.runtime/blender-monitor/`, incluindo `baseline-tests.log`, `motion-tests.log`,
`agent-tests.log`, `permissions-tests.log`, `queue-tests.log`, `effects-tests.log`,
`security-tests.log` e `final-tests.log`. Um teste novo usou inicialmente o botão
de envio desativado para tentar cancelar; o seletor do teste foi corrigido para
o botão Interromper e a suíte completa foi executada novamente.
### Interface e contratos preservados
`motion.css` adiciona animações curtas de entrada para mensagens novas, diálogos,
menus, anexos e painel lateral, mais transições de interação. Histórico paginado
é montado em DocumentFragment e não recebe animação de chegada. Movimento reduzido
do sistema é respeitado. Não há animação por token nem observador global adicional.
Eventos `vernaUI.onTexto` continuam usando `kind`, `request_id`,
`conversation_id`, `ui_request_id` e `text`; somente a geração ativa aceita deltas.
`reset` limpa a prévia, e o resultado final a substitui. Backend `workspace`
mantém `{ok,data}`. Paginação de mensagens mantém `offset`, `total` e IDs globais.
Confirmações mantêm ID e argumentos concretos; a expiração afeta só o ID correspondente.
Esses contratos são exercitados pelos testes Chromium com ponte isolada.
### Medições e limites explícitos
`benchmark.py` usa um banco temporário com 5.000 mensagens sintéticas. Comparação
de alternativas no mesmo código atual, não benchmark histórico de uma versão antiga:
| Operação | Tempo | Pico de alocação Python |
| --- | ---: | ---: |
| Carregar 5.000 mensagens | 21,078 ms | 8.259.089 bytes |
| Carregar página de 120 | 1,952 ms | 191.014 bytes |
| Busca por varredura completa | 1.691,860 ms | 8.152.043 bytes |
| Busca indexada, 20 resultados | 12,324 ms | 86.737 bytes |
Os valores são uma amostra local, não limites de desempenho. `tracemalloc` mede
alocações Python, não toda a RAM do processo ou da GPU. O throughput real de
inferência depende do modelo e do Ollama; os testes de fila validam exclusão,
prioridade e cancelamento, sem alegar melhoria de tokens/s.
### Falhas observadas na execução acompanhada
- O Ollama gerou tokens mas entregou uma resposta nativa vazia; a recuperação
  existente mudou para envelopes JSON sem repetir ações já concluídas.
- A primeira execução passou a repetir páginas de documentação e terminou quando
  uma geração ultrapassou 180 s. O log do servidor mostra geração ativa em cerca
  de 30 tokens/s, sem truncamento, seguida do cancelamento do cliente. Criar uma
  ferramenta permite 16.384 tokens, incompatíveis com esse prazo para este modelo.
  `VERNA_TOOL_CREATION_TIMEOUT` agora configura o prazo dessa operação, padrão
  900 s nos dois modos de chat. O prazo total `VERNA_TASK_TIMEOUT` continua valendo.
- Na retomada, o modelo chamou `gpu_status` em um computador sem `nvidia-smi`.
  O comando legado agora retorna estado `incomplete` com orientação para
  `gpu_stats`, sem tentar executar um binário inexistente.
- Aprovação de `create_tool` agora inclui verificação de identidade/conteúdo do
  arquivo gerado concreto, além da reserva exclusiva. Mudança durante a aprovação
  produz `conflict`; o arquivo alterado por outro editor é preservado.
- A tentativa que ficou inspecionando processos/GPU/rede foi cancelada
  cooperativamente e retomada com instrução focada e ferramentas limitadas à
  implementação/testes. Os registros anteriores permanecem no histórico.
- Blender portátil oficial foi preparado em `.runtime/blender/` para validação
  real. A instalação foi conferida contra SHA-256 publicado pelo Blender; não há
  dependência de `bpy` instalado na virtualenv da Verna.
### Ferramenta Blender registrada
`tools/generated/blender_model.py` foi registrado pelo fluxo `create_tool` e
carrega `tools/blender_support.py`. A Verna redigiu a chamada e o wrapper de
duas linhas. Duas propostas de schema foram recusadas porque tinham campos
inválidos ou no nível errado; a versão registrada corrigiu apenas esses
argumentos, preservou o wrapper proposto e foi auditada no histórico de ações.
`create_tool` agora valida o JSON Schema antes de persistir ferramentas futuras.
A ferramenta usa o executável do Blender, sem importar `bpy` no Python da Verna.
`create` cria um dos seis primitivos e salva `.blend`; `modify` aplica posição,
rotação em graus e escala ao objeto nomeado; `export` grava GLB ou OBJ; `preview`
renderiza PNG de 512×512. Aceita `blender_path` ou `VERNA_BLENDER_PATH`, com o
Blender portátil verificado como padrão deste workspace. Ações executadas pelo
núcleo exigem confirmação e conferem mudanças em `.blend`/arquivo de saída
durante a aprovação. `overwrite` precisa ser explícito para substituir um arquivo.
`tests/test_blender_support.py` passou com o Blender real: create → modify →
export → preview, conteúdo BLENDER/glTF/PNG e dispatch registrado com confirmação.
Artefatos de demonstração persistentes estão em
`.runtime/blender-monitor/artifacts/sample.blend`, `sample.glb`, `sample.obj` e
`sample.png`; `acceptance.json` registra as cinco chamadas concluídas. A prévia
foi inspecionada visualmente. Operações arbitrárias de modelagem de malhas,
materiais complexos e edição interativa da janela do Blender não fazem parte
dessas quatro ações.
Depois do registro, a própria Verna chamou `blender_model(action='create')`.
O resultado estruturado marcou `ok` e o arquivo real criado foi
`.runtime/blender-monitor/artifacts/verna-proof.blend` (377.266 bytes). A frase
final do modelo escreveu por engano `verna-aut_proof.blend`; esse nome não deve
ser usado como evidência. O histórico de ferramenta e o arquivo existente
confirmam o caminho correto. Isso é falha de narração do modelo, não de execução
do Blender.
A variante MTP-QAT entrou em repetição dentro da string `implementation` e
esgotou 16.384 tokens duas vezes; isso foi falha de geração do modelo. O modelo
VernaGem2 sem MTP-QAT produziu um wrapper utilizável, mas errou o schema
aninhado; a correção concreta está em `reviewed-create-tool.json`. O modelo
configurado globalmente não foi trocado, e logs brutos de diagnóstico permanecem
apenas nos arquivos locais da execução acompanhada.
O histórico abaixo descreve a implementação anterior e suas verificações originais.
Os dez itens foram implementados no núcleo, nas ferramentas e na interface.
## Configuração
- `VERNA_MODEL`: padrão `VernaGem2-MTP-QAT`, preservando o modelo anterior do núcleo.
- `VERNA_VISION_MODEL`: usa o modelo principal quando não informado.
- `VERNA_EMBED_MODEL`: padrão `nomic-embed-text`.
- Prazos de resposta, em segundos. Ajustáveis em Configurações › Prazos de resposta, valendo na próxima chamada ao modelo sem reiniciar; a variável de ambiente, quando definida, tem prioridade e trava o campo:
  - `VERNA_TASK_TIMEOUT`: prazo total da tarefa, ferramentas incluídas; padrão `3600`. Limita todos os outros.
  - `VERNA_CHAT_TIMEOUT`: cada chamada ao modelo no chat; padrão `3600`.
  - `VERNA_AUTONOMOUS_TIMEOUT`: cada chamada no modo autônomo; padrão `12000`.
  - `VERNA_TOOL_CREATION_TIMEOUT`: cada chamada ao criar uma ferramenta; padrão `1800`.
- `VERNA_DATA_DIR`: continua controlando a pasta de dados. A telemetria fica em `ollama-requests.sqlite3` (nome histórico), com retenção das últimas 5.000 chamadas, sem prompts, respostas ou credenciais.
As configurações são lidas ao iniciar o processo. Reinicie a Verna para carregar as alterações.
## Contrato de resultados
```json
{"result_version":1,"ok":true,"status":"ok","data":{"example":"value"},"error":null}
```
Os estados são `ok`, `error`, `blocked`, `declined`, `cancelled`, `timeout`, `conflict` e `incomplete`. Dados legados permanecem em `data`; prefixos conhecidos de erro são adaptados na fronteira de execução. `ok` indica retorno sem erro detectado, sem garantir o efeito de um serviço externo. O histórico de ações mantém `returned` para essa distinção. Consumidores que antes liam campos diretamente do retorno de `dispatch` devem usar `tools.tool_result.payload`.
## Verificação e limites
- **64 testes aprovados**: 50 de backend e 14 de frontend. Evidência em `.runtime/quality/all-tests.log`.
- `compileall` passou para `App`, `tools` e `tests`; `pip check` não encontrou dependências quebradas.
- Uma chamada real ao modelo configurado terminou com `done_reason=stop`, dois trechos de texto e telemetria registrada. O modelo respondeu `READY.`; a asserção de texto exatamente `READY` falhou por essa pontuação. O arquivo `.runtime/quality/ollama-smoke.json` preserva o resultado bruto e `ok:false` dessa asserção, sem nova tentativa.
- Captura da interface durante o streaming: `.runtime/quality/frontend-stream-mobile.png`.
- As reservas de arquivos coordenam agentes **dentro desta instância do processo**. Não substituem transações entre aplicativos nem bloqueiam editores externos. A verificação detecta mudanças desde a leitura e durante a confirmação. Arquivos de até 10 MB incluem hash do conteúdo; arquivos maiores usam identidade, tamanho e data de modificação para manter as leituras limitadas.
- Cancelamento de I/O de terceiros continua cooperativo: uma operação já iniciada pode aguardar o timeout da biblioteca. Processos executados por `execute_code`, `run_tests` e `run_command` têm a árvore encerrada quando o controle detecta cancelamento ou prazo excedido.
- A primeira abertura do banco de conversas constrói o índice FTS5 em uma transação. O tempo dessa primeira indexação depende do volume de histórico; as mensagens originais são preservadas.
```powershell
$env:TEMP=(Resolve-Path .runtime/quality).Path
$env:TMP=$env:TEMP
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m compileall -q App tools tests
.\.venv\Scripts\python.exe -m pip check
```
No sandbox do Windows desta sessão, o Playwright travou em `asyncio` ao criar o socket interno do loop. Os testes Chromium passaram na execução local fora desse sandbox, com a mesma virtualenv e os mesmos arquivos.
