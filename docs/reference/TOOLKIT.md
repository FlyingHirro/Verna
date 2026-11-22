> Documento detalhado preservado da organização anterior. Pode conter nomes,
> limites e resultados históricos. O guia mantido para o modelo é
> [VERNA.md](../../VERNA.md); confira o código atual antes de alterar comportamento.

# Toolkit da Verna

Projetos, tarefas, rotinas, resultados, memória visual e voz local:
veja [WORKSPACE.md](WORKSPACE.md) para os novos controles e exemplos.

As ferramentas são descobertas por `tools/registry.py` e enviadas ao modelo pelo `VernaCore`. Leitura, listagem e busca de arquivos usam `file_ops`; os antigos `read_file`, `list_files` e `file_search` foram removidos do catálogo. O modelo é configurável pelo ambiente e pela biblioteca local.

`file_ops(action='read')` substitui `read_file`; `action='list'` substitui
`list_files`; `action='glob', pattern='*nome*'` substitui a busca por nome de
`file_search`. Informe a pasta em `path`; use `next_offset` para continuar páginas.
Anexos e subagentes usam a mesma interface. Agentes de leitura recebem somente
ações de leitura, com bloqueio em execução para ações de escrita.

`execute_code` permanece porque prepara scripts Python temporários e imports do
projeto. `write_file` permanece por aceitar JSON nativo e preservar a ordem das
chaves. `fetch_page_js` mantém a extração de artigos em páginas renderizadas e é
usado pelos agentes de pesquisa. Essas ferramentas ainda têm funções distintas.

## Iniciar

Consulte [README.md](README.md) para instalar e iniciar o backend local atual.
Reinicie a Verna depois de alterar ferramentas nativas para atualizar o catálogo.

## Capacidades

| Área | Ferramentas e comportamento |
|---|---|
| Navegador | `browser`: Chromium com visão integrada (`observe`, `vision=auto/always/off`), captura e análise da tela no resultado e prévia no painel; referências `ref`, iframes e Shadow DOM aberto; leitura/busca, formulários e menus personalizados com espera/rolagem de opções; abas/pop-ups, histórico e screenshots. Reutilize `session` e as referências mais recentes. Veja [BROWSER.md](BROWSER.md). |
| Busca | `web_search`: DuckDuckGo → SearXNG → Wikipedia. `image_search`: DuckDuckGo → Bing, com URLs das imagens e das páginas de origem. |
| Páginas | `fetch_page`: HTML limpo, texto, JSON/XML ou texto de PDF. Mostra links observados. `fetch_page_js` para páginas renderizadas por JavaScript. URLs fornecidas pelo usuário também são aceitas, sem exigir busca prévia. HTTP(S) público; os bloqueios existentes a endereços locais foram preservados. |
| Download | `download_file` salva arquivos e imagens em Downloads. `download_via_click` atende páginas com controles de download. Arquivos baixados não são executados automaticamente. |
| Visão | `analyze_image`: PNG, JPG/JPEG, GIF, WebP, BMP, SVG e TIFF. Normaliza orientação/tamanho/transparência antes de enviar ao modelo. GIF e TIFF usam o primeiro frame/página. SVG não aceita referências externas. |
| Vídeo | `analyze_video`: 1–12 frames via FFmpeg; por padrão, amostra os primeiros 60 segundos. `start_seconds` e `duration_seconds` selecionam outro trecho, até uma hora. Informa os tempos amostrados. Não transcreve áudio. |
| Arquivos | `file_ops`: leitura, escrita, append, substituição literal, mover/renomear, exclusão, mkdir, listagem, glob recursivo, grep regex e CSV. `edit` exige a quantidade esperada de correspondências, por padrão uma. Não sobrescreve destinos por padrão. CSV lê, filtra por igualdade e calcula count/sum/min/max/mean das colunas numéricas. |
| Cálculo | `calculate`: operadores, `**`, pi/e/tau e funções como sqrt/sin/cos/log/exp/floor/ceil/round. Avaliação por AST, sem `eval` de Python. |
| Código | `execute_code`: Python ou shell (PowerShell no Windows), diretório opcional, timeout de até 1800 s, stdout/stderr/código de saída. Não é sandbox: tem os mesmos acessos do processo da Verna. `run_command` aceita comandos livres ou argv, cwd, ambiente, terminal ConPTY e sessões com process_session; ambos compartilham cancelamento e leases de recursos. |
| Texto e dados | `text_utils`: JSON, Base64 UTF-8, MD5/SHA-1/SHA-256/SHA-512, regex com timeout, estatísticas, URL parse, conversões de unidades, sorteio e diff. |
| Memória | `memory`: set/get/search/list/delete/reindex em SQLite, persistente entre sessões. Embeddings `nomic-embed-text` via Ollama. Sem embeddings, grava e busca lexicalmente, informando o modo. Reindexa depois. O core recupera memórias antes de conversar; o prompt orienta guardar proativamente fatos e preferências explícitos, sem segredos ou inferências. As notas antigas continuam acessíveis. |
| Gmail | `gmail_manager`: list/read/send/reply e attachments/download_attachment, com partes MIME aninhadas, corpo HTML e prevenção de sobrescrita/travessia de diretórios por nomes de anexos. |
| Desktop | `clipboard` lê/escreve/limpa texto. `desktop_open` abre arquivos no aplicativo padrão ou URLs no Edge/Chrome em top_left/top_right/bottom_left/bottom_right. `fresh_window` controla uma nova janela; retorna se conseguiu posicioná-la. |
| Tempo | `time_flow`: data, hora, dia da semana, fuso IANA opcional e sleep de até 60 s por chamada. |
| Agentes | `agent_team`: spawn/status/wait/send/receive/cancel. Mesmo modelo, cópia do contexto e mesmas ferramentas do chat; barramento por conversa. Até quatro threads ativas, profundidade de dois níveis e 32 agentes por conversa. As confirmações passam pela interface e são serializadas. `delegar_tarefa` permanece para pesquisa/leitura/escrita especializadas. |
| Música | `spotify`: status/devices/search/play/pause/next/previous/volume. Reprodução por ID de faixa ou URI de faixa/álbum/playlist. |
| Interação | `interactive_menu`: modal com setas, Enter, Tab, Escape e resposta livre opcional. Aguarda resposta real, cancela após cinco minutos. O core aceita callback `interact` para outras interfaces. |

Os limites de tamanho/tempo aparecem nos schemas ou nos erros das ferramentas. Cancelamento dos agentes é cooperativo entre rodadas/chamadas; uma operação em curso termina ou atinge seu próprio timeout. O Ollama pode serializar inferências conforme sua configuração e memória disponível, mesmo com agentes em threads concorrentes.

## Recuperação das chamadas de ferramentas

O chat começa usando chamadas nativas do Ollama. Se uma geração terminar sem texto ou chamadas e sem indicar limite de tokens, o core tenta novamente com um envelope JSON restrito e mantém esse transporte pelo restante da conversa em memória. Os schemas completos entram no contexto; resultados anteriores são preservados como dados. O envelope inteiro é validado antes do despacho: nomes indisponíveis, argumentos que não sejam objetos e JSON incompleto não são executados. As confirmações e o registro de ações continuam no mesmo caminho de execução.

A criação e atualização de ferramentas reutilizáveis é o procedimento da skill
`create-tool`, selecionável por `@create-tool`, `/skill create-tool` ou
`skills(action='read', name='create-tool')`. A antiga tool `create_tool` foi
removida do catálogo. A skill orienta a preparar uma especificação JSON e executar
seu script `skills/create-tool/scripts/manage_tool.py` usando `execute_code`.
O helper `tools/generated_tool_support.py` mantém validação de Python/JSON Schema,
escrita atômica e restauração da versão anterior quando uma importação falha.

`file_ops` e `write_file` direcionam alterações em `tools/generated` para essa
skill. Depois de executar código/comandos ou consultar uma sessão de processo,
o core atualiza o registro local, detectando ferramentas novas, alteradas ou
removidas. Erros de recarga aparecem em `generated_tools` nos dados do resultado.
As confirmações normais continuam valendo para escrita, execução de scripts e
cada execução da tool gerada. Em `execute_code(language='python')`, o `cwd` também
entra no caminho de importação, preservando o `PYTHONPATH` herdado.

A Verna recebe no prompt o caminho absoluto do diretório completo `tools`,
independentemente do projeto ativo, e autorização para inspecionar e editar seus
arquivos no trabalho solicitado. Ferramentas nativas e helpers usam `file_ops`
ou `write_file`; ferramentas em `tools/generated` usam a skill `create-tool` para edição,
com leitura disponível por `file_ops`. As confirmações de escrita continuam no
fluxo normal. Alterações de fonte nativa precisam de reinicialização da Verna.

## Contas e configuração

### Latência de entrada e cache de contexto

A cópia enviada ao modelo mantém o histórico estável antes dos dados variáveis
do turno (checkpoint, plano, memórias e trechos de outras conversas). Esses dados
ficam próximos do pedido atual, preservando seus papéis e as instruções de sistema.
O identificador interno da tarefa desktop continua no controle da aplicação;
o prompt recebe apenas a indicação estável de que há uma tarefa ativa.

As opções de `load_tools` usam descrições resumidas; a seleção continua carregando
o schema completo. Depois que o modelo usa um catálogo, sua cópia no prompt
preserva nomes/status e remove descrições repetidas. O histórico original e o
registro de ações são mantidos. A leitura de uma skill ativa suas instruções no
sistema e devolve metadados, evitando repetir o corpo no resultado da ferramenta.

O backend solicita `cache_prompt=true`. A telemetria registra
`prompt_cached_tokens` e `prompt_processed_tokens` quando o servidor os informa;
valores ausentes permanecem desconhecidos. Mudanças de modelo, schemas,
instruções, projeto ou histórico podem limitar o reaproveitamento. O modelo e as
configurações de thinking não são alterados por essa preparação do contexto.

As variáveis são opcionais, exceto as credenciais do Spotify ao usar essa integração:

| Variável | Padrão / uso |
|---|---|
| `VERNA_MODEL` | `VernaGem`, mesmo modelo para chat e agentes |
| `VERNA_VISION_MODEL` | Mesmo modelo do chat; precisa oferecer visão |
| `VERNA_EMBED_MODEL` | `nomic-embed-text` |
| `VERNA_DATA_DIR` | `%USERPROFILE%\.verna`, memória/screenshots/token Spotify |
| `VERNA_FFMPEG` | Caminho opcional do executável FFmpeg |
| `VERNA_BROWSER_EXE` | Caminho opcional de Edge/Chrome para abrir URLs no desktop |
| `SPOTIPY_CLIENT_ID` | Client ID do aplicativo Spotify (não é segredo) |
| `SPOTIPY_REDIRECT_URI` | URI cadastrada exatamente no aplicativo, por exemplo `http://127.0.0.1:8888/callback` |

Gmail usa o OAuth Desktop já existente: `%USERPROFILE%\.verna\credentials.json`, com fallback para `gmail_credentials.json`, ou `credentials_path`. Token em `gmail_token.json` ou `token_path`. A primeira autorização abre o navegador. Não é necessário colar tokens no chat. As operações continuam sujeitas à confirmação existente para ferramentas geradas.

Spotify usa autorização OAuth com PKCE, adequada ao aplicativo desktop: não pede nem armazena Client Secret. Para configurar a conta pessoal:

1. Entre em [developer.spotify.com/dashboard](https://developer.spotify.com/dashboard) com a conta Spotify do proprietário do aplicativo e crie um app em desenvolvimento. Copie o **Client ID** em Settings.
2. Em Settings → Redirect URIs, adicione exatamente `http://127.0.0.1:8888/callback` e salve. O host deve ser o IP `127.0.0.1` (não `localhost`) e o endereço precisa coincidir exatamente com o usado pelo app.
3. No PowerShell, grave o Client ID e redirect URI nas variáveis do seu usuário. Troque `COLE_SEU_CLIENT_ID` pelo ID copiado:

   ```powershell
   [Environment]::SetEnvironmentVariable("SPOTIPY_CLIENT_ID", "COLE_SEU_CLIENT_ID", "User")
   [Environment]::SetEnvironmentVariable("SPOTIPY_REDIRECT_URI", "http://127.0.0.1:8888/callback", "User")
   ```

4. Feche e abra a Verna de novo para ela carregar as variáveis. Peça **“mostra os dispositivos do Spotify”**. O navegador abrirá Spotify para você entrar e autorizar os escopos de leitura do estado e controle de reprodução. Depois da autorização, a Verna salva e renova o token em `%USERPROFILE%\.verna\spotify_pkce_token.json` (ou em `VERNA_DATA_DIR`).
5. Abra o Spotify em um dispositivo, por exemplo no próprio computador, e peça **“toque [música] no Spotify”**. `status` e `devices` verificam a autorização e encontram um aparelho ativo; `search` localiza faixas e `play` aceita um ID/URI retornado pela busca.

`play` também aceita `query` quando nenhum ID é informado; só retoma a reprodução
existente quando nem ID nem consulta forem fornecidos. O dispositivo é selecionado
explicitamente: usa o ativo ou o único disponível; dispositivos restritos, ausentes
ou ambíguos não recebem comandos.

Após enviar o comando, a ferramenta confere até quatro estados de reprodução,
com esperas curtas canceláveis. Só informa `playback_verified: true` quando a faixa
ou contexto solicitado está em reprodução no dispositivo esperado. Aceitação da
API sem confirmação retorna `incomplete`, preserva o estado observado e não
reenvia o comando automaticamente. Volume do dispositivo igual a zero também
é sinalizado. Isso verifica o estado do Spotify, não mede som nos alto-falantes.

No desktop, pedidos de uma faixa usam o álbum real da faixa com `offset.uri`
apontando para ela. Isso contorna a falha do cliente desktop em que uma lista de
URIs recebe sucesso da API, mas limpa a faixa e deixa `is_playing=false`.
O contexto de álbum pode continuar nas faixas seguintes ao terminar a música.
Outros dispositivos mantêm a chamada direta de URIs. O formato de contexto e
offset é [documentado pelo Spotify](https://developer.spotify.com/documentation/web-api/reference/start-a-users-playback);
o comportamento e a alternativa foram descritos em um
[relato de reprodução no fórum do Spotify](https://community.spotify.com/forum/en/discussion/7552922/web-api-me-player-play-returns-204-but-does-not-start-playback-and-clears-current-playback-desktop).

Verificação de 25/10/2026: um teste autorizado no EOUS reproduziu a aceitação sem
reprodução com URI direta; a chamada corrigida confirmou **Borderline — Tame
Impala**, URI e dispositivo corretos, em reprodução. Evidências locais em
`.runtime/spotify-diagnostics/live-play-before-fix.json` e `live-play-result.json`.
Os testes automatizados em `tests/test_spotify_playback.py` simulam a API e não
alteram a conta nem a reprodução.

Para um app em development mode, o dono do app precisa manter uma assinatura Premium ativa. O endpoint de reprodução também exige Premium na conta que está tocando e um dispositivo ativo. O modo de desenvolvimento permite até cinco usuários autorizados; outras contas devem ser adicionadas em Users and Access no Dashboard. Consulte [quota modes](https://developer.spotify.com/documentation/web-api/concepts/quota-modes) e [requisitos do redirect URI](https://developer.spotify.com/documentation/web-api/concepts/redirect_uri). Nenhum Client Secret deve ser colocado no chat nem nas variáveis deste fluxo PKCE.

## Exemplos para pedir no chat

- “Abra esta URL, preencha a busca com X e tire um screenshot.”
- “Procure imagens de pandas vermelhos e baixe a segunda.”
- “Analise os primeiros 30 segundos deste vídeo.”
- “No CSV deste caminho, filtre categoria igual a hardware e resuma os preços.”
- “Lembre que prefiro respostas curtas. O que você lembra das minhas preferências?”
- “Crie dois subagentes para analisar esses dois arquivos em paralelo e reúna os resultados.”
- “Mostre um menu para eu escolher entre PDF, texto e Markdown.”
- “Liste os anexos desta mensagem do Gmail e baixe o PDF.”
- “Busque esta música no Spotify e reproduza a primeira faixa.”

## Verificação

```powershell
.\.venv315\Scripts\python.exe -m unittest discover -s tests -v
.\.venv315\Scripts\python.exe -m compileall -q App tools
.\.venv315\Scripts\python.exe -m pip check
```

Os testes usam arquivos temporários, uma página local controlada e Chromium real. Cobrem sessão do navegador, clique/preenchimento/eval/screenshot, timeout de JavaScript, teclado/menu, arquivos/CSV, cálculo/utilitários, processos com timeout, persistência da memória, fluxo de ferramentas do core, contexto/agentes simultâneos, chamadas Spotify e anexos Gmail simulados. Nenhum teste envia e-mails ou controla uma conta Spotify.

Também foram verificados ao vivo: busca web/imagens, fetch HTML/texto, Chromium em página pública, embedding/busca semântica e visão com uma imagem sintética. A autenticação real do Gmail/Spotify e o posicionamento de uma janela pessoal não fazem parte da suíte automática.

Limitação observada neste computador: na verificação completa do chat, o Ollama carregou `VernaGem` em CPU (`size_vram=0`) e a chamada com o catálogo completo de ferramentas atingiu o timeout de 120 segundos já usado pelo core. O fluxo de tool calling foi validado com respostas simuladas; a latência de inferência local ainda depende da configuração de aceleração/modelo do Ollama. Os testes diretos de visão e embeddings funcionaram.

Os arquivos anteriores à implementação estão em `.toolkit-backup/`. Este diretório não participa do registro de ferramentas.

## Referências das integrações

- [Playwright: BrowserContext](https://playwright.dev/python/docs/api/class-browsercontext)
- [DDGS: backends de texto e imagens](https://github.com/deedy5/ddgs)
- [Ollama: embeddings](https://docs.ollama.com/api/embed)
- [Gmail: obter anexos](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages.attachments/get)
- [Spotify: iniciar/retomar reprodução e requisitos](https://developer.spotify.com/documentation/web-api/reference/start-a-users-playback)
- [Spotipy: OAuth e cliente](https://spotipy.readthedocs.io/en/2.26.0/)

## Lembretes com avisos e histórico de ações

A barra lateral agora tem **Lembretes** e **Histórico de ações**.

- Lembretes podem ser criados pela conversa ou pelo formulário. Use um horário exato ou um atraso relativo.
- A Verna envia uma notificação do Windows e um aviso dentro da interface. No painel/aviso é possível concluir, adiar por 10 minutos ou alterar o horário.
- A repetição é um intervalo fixo: 60 minutos, 24 horas ou 7 dias na UI; outros intervalos inteiros em minutos pela ferramenta.
- O agendador roda enquanto a aplicação está aberta, inclusive minimizada. Fechar a Verna encerra o agendador. Ao reabrir, avisos vencidos são entregues uma vez; repetições perdidas não geram uma fila de alertas.
- Lembretes antigos são preservados, mas textos vagos como “amanhã” não viram alarmes automaticamente. Use **Agendar / editar horário**.
- O fuso padrão é `America/Cuiaba`, configurável por `VERNA_TIMEZONE`. Datas sem offset usam esse fuso; horas ambíguas por mudança de relógio exigem offset explícito.

Exemplos da ferramenta `reminders`:

```json
{"acao":"adicionar","texto":"Fazer uma pausa","em_segundos":1200}
{"acao":"adicionar","texto":"Revisar a agenda","quando":"2026-12-01T09:00:00-04:00","repetir_minutos":1440}
{"acao":"adiar","id":1,"em_segundos":600}
{"acao":"concluir","id":1}
```

O histórico registra chamadas reais, argumentos, resultados, duração, conversa e origem (usuário, agente ou agendador), incluindo recusas e erros. O estado **Retornou** significa que a ferramenta respondeu, não que todo efeito externo foi confirmado. Os registros ficam em `%USERPROFILE%\.verna\actions.sqlite3` (ou `VERNA_DATA_DIR`); campos usuais de credenciais são mascarados e textos acima de 100 mil caracteres são truncados com indicação. O painel permite filtrar por conversa e carregar registros anteriores. Pensamentos do modelo não são registros de execução.

### Recuperação de respostas vazias

O chat deixa de inserir reclamações artificiais como “That was an empty response” no histórico. Com thinking ativo, a geração recebe pelo menos 4096 tokens; uma saída sem resposta nem chamada de ferramenta pode receber uma única nova tentativa com mais espaço, mantendo o nível de thinking. Se continuar vazia, a Verna interrompe e mostra o erro. O motivo de término e a contagem de tokens retornados pelo Ollama são preservados para diagnóstico. Os subagentes também limitam a repetição de respostas vazias.

Reinicie a Verna depois de atualizar o código. Isso carrega o novo agendador/painel e descarta os avisos artificiais que existiam apenas no histórico em memória.

