> Documento detalhado preservado da organização anterior. Pode conter nomes,
> limites e resultados históricos. O guia mantido para o modelo é
> [VERNA.md](../../VERNA.md); confira o código atual antes de alterar comportamento.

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
Em **Configurações → Modelo e inferência**, escolha o GGUF e, no mesmo cartão,
ajuste contexto, draft/MTP, geração, GPU, cache KV, projetor e embeddings.
**Carregar modelo** carrega o modelo escolhido com esses ajustes, uma única vez,
e só então persiste a escolha; **Salvar sem carregar** guarda tudo para a próxima mensagem.
Uma falha preserva a configuração anterior e permite outra tentativa sem reiniciar.

As preferências ficam em `config/llamacpp.json`, fora dos logs de execução.
Instalações antigas migram automaticamente de `.runtime/llamacpp.json`, mantendo
o arquivo antigo como cópia. `VERNA_LLAMACPP_CONFIG` continua permitindo outro
caminho. O perfil de chat se chama `chat`; aliases e capacidades vêm do GGUF.
Não é necessário sincronizar nomes de modelo com variáveis de ambiente.

Os executáveis e modelos desta máquina ficam em `%LOCALAPPDATA%\Verna\runtime`
e `%LOCALAPPDATA%\Verna\models`.
O encoder roda na CPU, sem descarregar o chat da GPU. Memórias indexadas com
outro encoder podem ser atualizadas com `memory(action="reindex")`.

Com o runtime configurado:

```powershell
.\.venv\Scripts\python.exe App\verna_ui_bridge.py
```

Os ajustes de inferência estão na interface; `tools/model_config.py` define os
identificadores internos dos serviços de chat e embeddings. O llama.cpp é carregado sob demanda
e encerrado com a aplicação; contexto, streaming, pensamento e chamadas de
ferramentas passam pelo adaptador local. Algumas ferramentas dependem de
aplicativos externos ou de configuração própria, como Blender, Spotify e OAuth
do Google.

## Recursos

### Escolher um modelo

Em **Configurações → Modelo e inferência**, use **Escolher pasta** para apontar para
seus GGUFs (subpastas também são pesquisadas), ou **Abrir pasta** para adicionar
arquivos à biblioteca atual. Clique em **Atualizar lista** e escolha o modelo.
Escolher não carrega nada: camadas, limite de contexto, MTP, projetor detectado e
o comando de **Como o modelo vai iniciar** passam a mostrar uma prévia desse GGUF,
para ajustar o carregamento antes. A escolha fica salva para a próxima abertura.
Não é necessário editar JSON nem calcular hashes manualmente.

Os ajustes ficam em **Carregamento**, **Geração** e **Arquivos e servidor**.
Use os sliders ou digite um valor exato ao lado. O offload da GPU acompanha as
camadas do GGUF escolhido, incluindo a saída, com opções **Automático** e
**Usar máximo**. **Carregar modelo** aplica modelo e ajustes juntos;
**Descartar ajustes** volta ao que está salvo.

A biblioteca lê arquitetura, camadas, contexto e template do GGUF. Pensamento é
inferido do template; o runtime usa o parser nativo do llama.cpp. Isso não garante
que todo GGUF seja compatível com a versão instalada do runtime. Se a carga
falhar, a seleção anterior é preservada. A troca é bloqueada durante uma geração.
Novos modelos usam até 32768 tokens de contexto e começam sem draft/MTP.
Para visão, um projetor chamado `<nome-do-modelo>-mmproj.gguf` na mesma pasta
é associado ao modelo; quando só há um projetor na pasta, ele também pode ser
detectado. O arquivo pode ser alterado na interface. Os embeddings continuam
independentes, na CPU. Ao trocar o encoder, use `memory(action="reindex")`;
vetores de encoders diferentes não são comparados, e a busca por palavras continua.

**Tokens de draft** define quantos tokens sugerir; **0** desativa. O modo
automático usa as camadas MTP do próprio GGUF quando presentes, sem exigir outro
arquivo. Um draft separado requer um GGUF compatível; assistentes MTP e drafts
convencionais usam modos distintos. A seleção anterior é mantida se o runtime
rejeitar a combinação. Os ajustes de contexto, draft, arquivos auxiliares e
amostragem são lembrados por modelo.

O seletor **Pensamento**, no menu **+** da conversa, mostra os níveis aceitos pelo
template do modelo. A escolha é preservada também durante a recuperação de uma
resposta inválida. Templates antigos do Gemma 4 recebem uma correção no prefixo
do canal nativo, inclusive após ferramentas. O pensamento real é transmitido
separadamente e mantido no contexto das chamadas; nenhum raciocínio é fabricado.
**Limite de pensamento** permite limitar os tokens desse canal. No automático,
até um quarto da saída (máximo de 1024 tokens) fica reservado para a resposta
final; o llama.cpp encerra o canal nativo ao atingir o orçamento.

- Respostas e pensamento em streams separados; **Interromper** ou **Ctrl+S**
  preserva a resposta parcial no contexto da conversa.
- Anexos com prévias de imagens e texto, projetos, tarefas e arquivos de resultado.
- Memória local em SQLite e recuperação de contexto de conversas anteriores.
- Digite **@** para buscar **skills**, **ferramentas** e **Anexar arquivos**.
  Use ↑/↓ e Enter/Tab ou clique. `@research` e `@review-code` ativam os procedimentos
  antes da primeira inferência; `@file_ops` carrega a ferramenta. A seleção só vale
  para o pedido enviado. `/skills` e `/skill nome sua tarefa` continuam disponíveis.
- Ferramentas nativas e geradas, com validação e confirmações aplicadas pelo runtime.

## Android: controle remoto do PC

O **Verna Remote** é um app Android leve para conversar e controlar a Verna aberta
no computador. Não baixa nem executa modelos no celular. Inclui histórico,
streaming, modo autônomo, interrupção, confirmações e seleção de modelos do PC.

No desktop, abra **Configurações → Celular Android → Ativar acesso**. Instale o
APK no Android e informe o endereço e a chave exibidos no PC. Use a mesma rede
de confiança ou uma VPN privada. O acesso é desativado ao fechar a Verna.

Instalação, compilação e limites da primeira versão: [ANDROID.md](ANDROID.md).

## Organização

- `App/verna_core.py`: personalidade, conversa e execução de ferramentas.
- `VERNA.md`: instruções operacionais da assistente.
- `App/harness.py` e `App/runtime_harness.py`: contexto, turnos e streaming.
- `skills/`: procedimentos reutilizáveis.
- `tools/`: ferramentas e armazenamento.
- `tests/`: regressões de backend e interface com transportes simulados.

Consulte [WORKSPACE.md](WORKSPACE.md), [RUNTIME_HARNESS.md](RUNTIME_HARNESS.md)
e [skills/README.md](../../skills/README.md) para detalhes.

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
