# Verna

Assistente pessoal para Windows com interface desktop em pywebview e modelos
locais pelo Ollama. Inclui ferramentas, projetos, histórico de conversas, memória
persistente, skills em Markdown e execução autônoma com confirmação de ações.

## Executar

Instale Python 3.12 ou superior e o Ollama. Na pasta do projeto:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
```

Configure um modelo de chat com suporte às ferramentas utilizadas e um modelo de
embeddings disponível no seu Ollama:

```powershell
$env:VERNA_MODEL = "nome-do-seu-modelo"
$env:VERNA_EMBED_MODEL = "nome-do-seu-modelo-de-embeddings"
.\.venv\Scripts\python.exe App\verna_ui_bridge.py
```

Os padrões estão em `tools/model_config.py`. O servidor Ollama local é detectado
ou iniciado pela aplicação. Algumas ferramentas dependem de aplicativos externos
ou de configuração própria, como Blender, Spotify e OAuth do Google. O backend
llama.cpp é opcional e requer configuração adicional.

## Recursos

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

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
.\.venv\Scripts\python.exe -m compileall -q App tools tests
```

Os testes de interface exigem o Chromium instalado pelo Playwright. As verificações
simuladas não comprovam a qualidade ou os efeitos externos do modelo real.
