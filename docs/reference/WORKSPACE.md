> Documento detalhado preservado da organização anterior. Pode conter nomes,
> limites e resultados históricos. O guia mantido para o modelo é
> [VERNA.md](../../VERNA.md); confira o código atual antes de alterar comportamento.

# Recursos de trabalho da Verna

## Personalidade e instruções de operação

Procedimentos reutilizáveis estão disponíveis como skills: use `/skills` para
listar e `/skill depurar descreva o problema` para ativar. Consulte
[skills/README.md](../../skills/README.md) para instalar ou criar outras.

A harness de execução está em `App/runtime_harness.py`: controla turnos,
cancelamento, prazos e streaming com fila limitada. Detalhes e limites em
[RUNTIME_HARNESS.md](RUNTIME_HARNESS.md).

`PERSONALIDADE`, em `App/verna_core.py`, contém a identidade, o humor e a voz.
O arquivo [VERNA.md](../../VERNA.md), na raiz da aplicação, contém as instruções de
trabalho: ferramentas, permissões, pesquisa, memória, continuidade, verificação
e modo autônomo. Não é necessário duplicar essas regras no prompt da personalidade.

`App/harness.py` carrega esse arquivo por caminho absoluto, independentemente
da pasta do projeto ativo. O conteúdo entra na mesma mensagem de sistema da
personalidade; instruções explícitas do projeto são reunidas nela antes do envio.
Referências, memórias e resumos continuam como dados, sem promoção a instruções.
O arquivo deve usar UTF-8 e conter até 16.000 caracteres. Arquivo ausente, vazio,
ilegível ou acima do limite gera erro explícito, sem executar o turno sem as regras.

Após reiniciar a aplicação para carregar este código, alterações em `VERNA.md`
são lidas no início do próximo turno principal, inclusive em conversas abertas.
Agentes de equipe mantêm a cópia de contexto recebida do pai; subagentes
especializados mantêm suas regras e ferramentas restritas.

As correções de contexto, modelos, ferramentas, permissões, concorrência,
cancelamento, telemetria, streaming e histórico estão descritas em
[QUALITY_IMPROVEMENTS.md](QUALITY_IMPROVEMENTS.md), com os resultados de verificação.

Reinicie a Verna para carregar a interface e as ferramentas novas:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe App\verna_ui_bridge.py
```

As dependências foram instaladas neste ambiente e o modelo de transcrição
`small` foi baixado para o cache local. O avatar não faz parte desta atualização.

## Conversar e anexar

- Enter envia; Shift+Enter quebra a linha. A entrada cresce até o limite visual.
- Cole imagens ou arraste arquivos para o chat; o limite de importação é 25 MB por arquivo.
- O botão `+` continua oferecendo o seletor nativo de arquivos e os modos existentes.
- Respostas aceitam títulos, listas, tabelas e código com destaque. Há botões para
  copiar a resposta, copiar código e ouvir/parar a leitura.
- `Tela` captura a tela inteira e mostra uma prévia. Escolha **Anexar à pergunta**
  para enviá-la à análise ou descarte a captura. Não existe observação contínua.

## Projetos e memórias

Em **Gerenciar projetos**, crie um projeto com nome, pasta, instruções e referências.
Use **Mover conversa** para associar a conversa atual; o filtro da barra lateral
organiza a lista. Novas conversas criadas com um projeto selecionado herdam essa
associação. Arquivar mantém os dados e as conversas acessíveis.

As instruções entram no contexto do projeto; arquivos de texto pequenos entram
como referência limitada. PDFs e arquivos maiores permanecem referenciados pelo
caminho para consulta por ferramentas. Caminhos relativos de leitura, escrita,
execução e testes são resolvidos na pasta do projeto, sem alterar o diretório
global do processo. A recuperação automática de outras conversas fica no mesmo
projeto; buscas explicitamente pedidas no histórico continuam disponíveis.

Em **Memórias**, busque, adicione, corrija e exclua fatos pessoais. A lista tem
páginas de 30 itens. As memórias pessoais são globais. A atualização semântica
usa o modelo de embeddings já configurado; se ele não estiver disponível, o fato
continua salvo com busca lexical.

## Tarefas, resultados e retomada

Cada mensagem enviada cria uma execução em **Tarefas**. O painel mostra objetivo,
estado, etapa, pendências declaradas, agentes e chamadas reais de ferramentas.
Abra **Histórico completo** para ver o checkpoint guardado, com até 50 eventos
recentes e trechos limitados dos resultados. O Histórico de ações existente
continua sendo o registro detalhado de chamadas, com seus próprios limites.

As tarefas principais e as rotinas compartilham uma fila serial. Agentes internos
podem trabalhar em paralelo durante uma tarefa. Cancelar é cooperativo: chamadas
que já estão executando terminam ou atingem seu timeout.

Tarefas que estavam na fila ou executando quando a aplicação encerrou aparecem
como interrompidas ao reabrir. **Retomar** cria outra execução com o objetivo,
pendências e evidências anteriores, orientando a conferir o estado atual antes
de agir. Não reproduz automaticamente uma sequência de ferramentas; os registros
não são tratados como instruções. Isso não oferece transações ou garantia de
execução única para serviços externos: o modelo precisa verificar os efeitos.

**Retomar contexto**, acima do chat, mostra decisões e pendências declaradas,
arquivos e o último pedido/resposta. Conversas antigas recebem um extrato das
últimas mensagens; dados posteriores deixam o cartão marcado como desatualizado.

**Resultados** lista arquivos identificados nos retornos de ferramentas, destinos
de escrita e arquivos declarados pelo modelo. Permite prévia, abrir no aplicativo
padrão, copiar caminho e mostrar na pasta. Imagens e PDFs são renderizados na
própria aplicação; PDFs têm navegação por página. HTML roda em um frame isolado,
sem scripts, rede ou acesso à ponte Python. A prévia aceita até 20 MB.

## Rotinas

Em **Rotinas**, crie uma tarefa única, por intervalo em minutos ou semanal.
O fuso padrão é `America/Cuiaba`. Também pode pedir no chat:

> Toda sexta às 9h, pesquise artigos recentes sobre materiais compósitos e salve um relatório no meu projeto.

A ferramenta `routines` permite ao modelo cadastrar e consultar a agenda.
`task_progress` registra etapa, decisões, arquivos e pendências da tarefa atual;
ela não substitui os testes nem o mecanismo existente de conclusão do looping.

As rotinas funcionam enquanto a aplicação estiver aberta ou minimizada. Cada
execução tem conversa própria, histórico e notificação. Ações que exigem confirmação
continuam aguardando resposta na interface, com identificação da conversa/tarefa.
Ao reabrir, execuções perdidas ficam sinalizadas: use **Executar uma vez** para
recuperar uma ocorrência. Pausar impede execuções futuras; cancelar uma execução
em andamento é feito em Tarefas. Não há serviço nem inicialização automática no Windows.

## Voz local, com preferência por inglês

- **Mic** inicia a gravação; clique novamente para parar. A gravação para após
  dois minutos. Revise a transcrição no campo de mensagem antes de enviar.
- A transcrição usa faster-whisper `small`, CPU/int8 e detecção de idioma.
  Português e inglês são aceitos; nenhum áudio é enviado a um serviço de transcrição.
- Em **Voz**, prepare o modelo, escolha uma voz instalada ou teste a leitura.
  A leitura prefere uma voz inglesa dos EUA, seguida de outra voz inglesa.
- A voz não traduz as respostas nem muda o idioma da conversa. A leitura só
  começa ao clicar **Ouvir**; não há leitura automática nem escuta contínua.
- Se faltar voz, instale uma em Configurações do Windows → Hora e idioma → Fala,
  ou selecione outra voz já instalada. Neste computador foram encontradas
  Microsoft David Desktop e Microsoft Zira Desktop, ambas `en-US`.

## Dados e verificação

Projetos, vínculos, tarefas, resumos, rotinas e preferências ficam em
`%USERPROFILE%\.verna\workspace.sqlite3`, respeitando `VERNA_DATA_DIR`.
O banco de conversas e o banco de memórias existentes continuam em seus locais.
A primeira migração de um banco de workspace existente cria uma cópia `.pre-v1.bak`.
Anexos importados e capturas ficam em `attachments/` e `screenshots/` no diretório
de dados. Não são apagados ao remover um chip ou descartar a prévia.

Verificação local:

```powershell
$env:TEMP=(Resolve-Path .runtime).Path
$env:TMP=$env:TEMP
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m compileall -q App tools
.\.venv\Scripts\python.exe -m pip check
```

Os testes novos usam bancos e arquivos temporários. Cobrem migração, isolamento,
fila, retomada, agenda, memórias, PDFs e a interface em Chromium. Evidências locais
ficam em `.runtime/workspace-*.png`, `.runtime/workspace-full-tests.log` e
`.runtime/workspace-model-smoke.json`. O teste com o Ollama real registrou
`task_progress` e terminou com `READY`; áudio em inglês gerado localmente foi
transcrito corretamente e o dispositivo de entrada foi verificado.

Os recursos JavaScript estão incluídos localmente em `App/ui/vendor`, junto com
versões e licenças; a renderização do chat não depende de uma CDN.
