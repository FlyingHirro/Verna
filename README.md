# Verna

Assistente pessoal para Windows com interface desktop, modelos GGUF locais via
llama.cpp, ferramentas, projetos, memória e skills.

O guia central de operação e desenvolvimento é [VERNA.md](VERNA.md). Ele reúne
as informações necessárias ao modelo e é carregado pelo aplicativo a cada turno
principal. O projeto **Verna** usa esse mesmo arquivo como referência.

## Instalar e executar

Com Python 3.14 (versão testada), na pasta do projeto:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe App\verna_ui_bridge.py
```

Na primeira execução, abra **Configurações → Modelo e inferência**. Escolha a
pasta que contém os pesos GGUF e selecione um modelo; em **Arquivos e servidor**,
escolha o executável `llama-server.exe` e a DLL de backend de GPU da sua
distribuição do llama.cpp. **Carregar modelo** aplica tudo de uma vez: o
aplicativo verifica o carregamento e só então salva a seleção.
A configuração fica em `config/llamacpp.json`, fora do Git. Dados pessoais
usam `%USERPROFILE%\.verna` ou a pasta indicada por `VERNA_DATA_DIR`.

## Terminal (`verna`)

Para usar a Verna em qualquer terminal, adicione `bin` ao PATH do usuário uma vez
e abra um terminal novo:

```powershell
.\.venv\Scripts\python.exe App\verna_cli.py --install-path
```

Em qualquer pasta, `verna` abre uma sessão de chat com essa pasta como pasta de
trabalho. Com o aplicativo aberto, o terminal usa o motor dele; sem o aplicativo,
o próprio terminal carrega o modelo (só chat: sem rotinas, lembretes, voz ou
celular). As conversas aparecem também no aplicativo. A interface do terminal
fica em inglês.

O `verna` interativo abre um aplicativo de tela cheia (TUI): tela inicial, chat, painel
lateral, modos Chat/Auto/Plan (Plan = somente leitura no turno), paleta de comandos,
`/changes` e `/undo` e temas. `verna --inline` mantém o modo de linhas anterior;
`verna -p` não muda.

| Uso | Faz |
|---|---|
| `verna` / `verna "pedido"` | sessão interativa (opcionalmente já enviando o pedido) |
| `verna -c` / `verna -r [id]` | continua a última conversa da pasta / escolhe uma |
| `verna -p "pedido"` | responde e sai; `--output-format text\|json\|stream-json`; stdin em pipe é anexado |
| `--model`, `--effort`, `--permission`, `--auto` | modelo, nível de raciocínio, permissão só desta sessão, tarefa autônoma |
| `/model`, `/effort`, `/permissions` | troca modelo (global e salvo), raciocínio, permissão da sessão |
| `/resume`, `/new`, `/auto <tarefa>`, `/status`, `/help`, `/exit` | conversas, tarefa autônoma, estado, ajuda, sair |
| `@arquivo`, `!comando` | anexa um arquivo; executa um comando na pasta e envia a saída junto |
| Enter / Shift+Enter / Esc | envia / nova linha / interrompe a resposta (modo `--inline`) |

Teclas da tela cheia:

| Tecla | Faz |
|---|---|
| Enter | envia |
| Shift+Enter / Ctrl+J | nova linha |
| Esc | interrompe a resposta (nega uma aprovação aberta) |
| Tab | alterna o modo: Chat / Auto / Plan |
| Ctrl+P | paleta de comandos |
| Ctrl+B | mostra / oculta o painel lateral |
| Ctrl+L | conversas |
| Ctrl+K | modelo |
| Ctrl+T | raciocínio |
| Ctrl+O | expande a última ferramenta |
| F1 | ajuda com as teclas |
| Ctrl+D | sai |

## Validar

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
.\.venv\Scripts\python.exe -m compileall -q App tools tests
```

Testes de interface exigem o Chromium do Playwright. Transportes simulados não
comprovam a qualidade do modelo real nem efeitos em serviços externos.

Os manuais detalhados e relatórios anteriores estão em [docs/reference/](docs/reference/),
identificados como material histórico. Procedimentos carregados sob demanda
continuam em [skills/](skills/README.md).

## Integrações MCP

Conecte servidores locais ou remotos em **Configurações → MCP**.
Veja o [guia de configuração](docs/MCP.md).
