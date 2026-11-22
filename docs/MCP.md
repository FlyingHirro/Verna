# MCP na Verna

A Verna funciona como cliente MCP: conecta servidores e usa suas ferramentas.
Suporta processos locais por **stdio** e servidores **Streamable HTTP**, com sessões
persistentes enquanto o aplicativo está aberto. Não é um servidor MCP para outros clientes.

## Configurar

1. No ambiente Python que executa a Verna, instale `python -m pip install -r requirements-mcp.txt`.
2. Abra **Configurações → MCP** e insira o JSON fornecido pelo servidor.
3. Salve e escolha **Conectar e listar ferramentas** para verificar a conexão.
4. No chat, peça: “Liste os servidores MCP e use as ferramentas do servidor meu-servidor”.

```json
{
  "mcpServers": {
    "meu-servidor": {
      "command": "C:/caminho/python.exe",
      "args": ["C:/caminho/servidor.py"],
      "env": {"API_KEY": "${MINHA_API_KEY}"},
      "timeout": 60
    },
    "remoto": {
      "url": "https://seu-servidor.example/mcp",
      "headers": {"Authorization": "Bearer ${MCP_TOKEN}"},
      "enabled": false
    }
  }
}
```

Use o executável e os argumentos indicados na documentação do servidor. `cwd` é
opcional para processos locais. Para servidores Node, `command` pode ser `npx`
(no Windows, use o caminho de `npx.cmd` se necessário). A Verna não usa shell para
interpretar o comando. Variáveis `${VAR}` precisam existir no ambiente do processo
da Verna; reinicie o app se mudar essas variáveis fora dele.

Também é possível editar `config/mcp.json` diretamente; a próxima operação lê a
configuração. Esse arquivo é ignorado pelo Git, mas contém em texto simples os
valores literais que você salvar. Prefira referências a variáveis para segredos.
Salvar pela interface encerra as sessões existentes; a próxima chamada reconecta.

## Como as ferramentas aparecem

O catálogo da Verna contém `mcp`. O modelo carrega essa ferramenta com `load_tools`,
usa `list_servers`, depois `list_tools` para obter os nomes e os schemas completos,
e chama `call_tool` com `server`, `tool` e `arguments`. Os argumentos são validados
contra o schema do servidor antes da execução. Resultados estruturados e blocos de
conteúdo MCP são preservados no resultado da ferramenta; imagens não são anexadas
automaticamente como entrada visual ao modelo.

Conectar pode iniciar um processo local, por isso tanto `list_tools` quanto
`call_tool` passam pela confirmação normal do chat. O botão de teste nas
configurações solicita explicitamente essa conexão. Servidores não iniciam ao abrir
o app. Chamadas têm prazo de 1 a 600 segundos (padrão: 60), respeitam cancelamento e
não são repetidas automaticamente após falha. Cancelar uma chamada não garante
desfazer efeitos que o servidor já tenha executado.

Esta primeira integração cobre **tools**. Recursos, prompts MCP, transporte SSE
legado e login OAuth interativo ainda não têm suporte. Servidores remotos que exigem
autenticação podem receber headers configurados pelo usuário.
