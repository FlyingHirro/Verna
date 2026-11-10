# Verna

Assistente pessoal para Windows com interface desktop em pywebview e modelos
locais pelo llama.cpp. Inclui ferramentas, projetos, histórico de conversas, memória
persistente, skills em Markdown e execução autônoma com confirmação de ações.

## Executar

Instale Python 3.12 ou superior. Na pasta do projeto:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
```

O chat, a visão, os agentes e os embeddings da memória usam llama.cpp.
O Ollama não é necessário. Configure o runtime local em
`.runtime/llamacpp.json` (ou indique outro arquivo com `VERNA_LLAMACPP_CONFIG`).
O arquivo contém os caminhos e SHA-256 do executável `llama-server`, backend GPU,
GGUF, projetor, draft e encoder em `embedding` (alias, modelo, SHA-256 e porta).
O perfil `production_v5.alias` deve coincidir com
`VERNA_MODEL`. A configuração desta máquina já está em `.runtime/llamacpp.json`.
Ela usa o mesmo GGUF do VernaGem2, contexto de 131072 tokens e draft de 2 tokens.

Os executáveis e modelos desta máquina ficam em `%LOCALAPPDATA%\Verna\runtime`
e `%LOCALAPPDATA%\Verna\models`, separados da instalação e dos dados do Ollama.
O encoder roda na CPU, sem descarregar o chat da GPU. Memórias indexadas com
outro encoder podem ser atualizadas com `memory(action="reindex")`.

Com o runtime configurado:

```powershell
$env:VERNA_MODEL = "VernaGem2"
$env:VERNA_EMBED_MODEL = "EmbeddingGemma2"
.\.venv\Scripts\python.exe App\verna_ui_bridge.py
```

Os padrões estão em `tools/model_config.py`. O llama.cpp é carregado sob demanda
e encerrado com a aplicação; contexto, streaming, pensamento e chamadas de
ferramentas passam pelo adaptador local. Não há inicialização nem chamadas ao
servidor Ollama no backend padrão. O backend anterior permanece opcional:
instale `ollama>=0.6,<1` via pip e defina `$env:VERNA_BACKEND = "ollama"` e o
encoder disponível nele antes de abrir a Verna. Reinicie a aplicação após
alterar o backend. Algumas ferramentas dependem de aplicativos externos ou de
configuração própria, como Blender, Spotify e OAuth do Google.

## Recursos

### Escolher um modelo

Em **Configurações → Modelo local**, use **Escolher pasta** para apontar para
seus GGUFs (subpastas também são pesquisadas), ou **Abrir pasta** para adicionar
arquivos à biblioteca atual. Clique em **Atualizar lista**, escolha o modelo e
clique em **Carregar modelo**. A escolha fica salva para a próxima abertura.
Não é necessário editar JSON nem calcular hashes manualmente.

A biblioteca lê arquitetura, camadas, contexto e template do GGUF. Pensamento é
inferido do template; o runtime usa o parser nativo do llama.cpp. Isso não garante
que todo GGUF seja compatível com a versão instalada do runtime. Se a carga
falhar, a seleção anterior é preservada. A troca é bloqueada durante uma geração.
Novos modelos usam até 32768 tokens de contexto e começam sem draft/MTP.
Para visão, um projetor chamado `<nome-do-modelo>-mmproj.gguf` na mesma pasta
é associado ao modelo. Os embeddings da memória continuam independentes.

- Respostas e pensamento em streams separados; **Interromper** ou **Ctrl+S**
  preserva a resposta parcial no contexto da conversa.
- Anexos com prévias de imagens e texto, projetos, tarefas e arquivos de resultado.
- Memória local em SQLite e recuperação de contexto de conversas anteriores.
- `/skills` lista os procedimentos; `/skill depurar sua tarefa` ativa um deles.
- Ferramentas nativas e geradas, com validação e confirmações aplicadas pelo runtime.

## Organização

- `App/verna_core.py`: personalidade, conversa e execução de ferramentas.
- `VERNA.md`: instruções operacionais da assistente.
- `App/harness.py` e `App/runtime_harness.py`: contexto, turnos e streaming.
- `skills/`: procedimentos reutilizáveis.
- `tools/`: ferramentas e armazenamento.
- `tests/`: regressões de backend e interface com transportes simulados.

Consulte [WORKSPACE.md](WORKSPACE.md), [RUNTIME_HARNESS.md](RUNTIME_HARNESS.md)
e [skills/README.md](skills/README.md) para detalhes.

## Dados locais

Bancos, caches, capturas, credenciais e configurações locais ficam fora do Git.
`VERNA_DATA_DIR` permite escolher a pasta dos dados da aplicação. Não coloque
tokens em arquivos de código. A busca web usa DuckDuckGo, com SearXNG local e
Wikipedia como alternativas. Para configurar o SearXNG, copie
`searxng/settings.example.yml` para `searxng/settings.yml` e gere uma chave própria.

## Testes

A integração opcional com bot do Discord recebe menções nos servidores e responde
com a Verna. Configuração, permissões e isolamento de histórico: [DISCORD.md](DISCORD.md).

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
.\.venv\Scripts\python.exe -m compileall -q App tools tests
```

Os testes de interface exigem o Chromium instalado pelo Playwright. As verificações
simuladas não comprovam a qualidade ou os efeitos externos do modelo real.
