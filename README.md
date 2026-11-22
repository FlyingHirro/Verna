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

Na primeira execução, abra **Configurações → Runtime → Arquivos e servidor**.
Escolha o executável `llama-server.exe` e a DLL de backend de GPU da sua
distribuição do llama.cpp, depois aplique os ajustes. Em **Modelo local**,
escolha a pasta que contém os pesos GGUF, selecione um modelo e clique em
**Carregar modelo**. O aplicativo verifica o carregamento e salva a seleção.
A configuração fica em `config/llamacpp.json`, fora do Git. Dados pessoais
usam `%USERPROFILE%\.verna` ou a pasta indicada por `VERNA_DATA_DIR`.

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
