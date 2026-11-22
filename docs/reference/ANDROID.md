# Verna Remote 2.1 para Android

O app opera a Verna aberta no Windows. O PC executa os modelos, ferramentas,
pesquisas, agendamentos e a transcrição. O Android captura voz e arquivos,
reproduz a leitura em voz alta e mostra o estado compartilhado.

## Instalar e conectar

1. Reabra a Verna no PC com esta versão do código.
2. Instale `output/android/Verna-Remote-2.1.0-debug.apk` sobre a versão anterior.
   O pacote e a assinatura de desenvolvimento preservam o pareamento existente.
3. Abra **Configurações → Celular Android** no PC e escolha como conectar.

**Fora de casa.** Conecte o Tailscale no Windows e no app Tailscale do Android,
na mesma rede Tailscale. Na Verna, clique em **Ativar via Tailscale**. A Verna
detecta o IPv4 do PC e abre a porta `8765` nesse endereço. Se conectou a VPN
com as configurações abertas, clique em **Atualizar endereços**.

**Na rede local.** Clique em **Ativar na rede local** e use o endereço Wi-Fi
do PC, como `http://192.168.1.10:8765`. Uma VPN privada com rota para esse
endereço também pode usá-lo. Use HTTP local apenas numa rede de confiança.

No Verna Remote, informe o endereço e a chave exibidos no PC. Em ambos os
modos, o app aceita o IPv4 sozinho e completa `http://` e `:8765`.
Se já estiver pareado com esse PC, toque no indicador **PC** no topo, escolha
**Trocar endereço** e confirme com a chave atual para preservar seus rascunhos.
Se o Firewall do Windows bloquear a conexão, permita TCP `8765` para o Python
somente na interface ou rede privada usada. Mantenha a porta fora do
redirecionamento do roteador.

A chave e os rascunhos são criptografados com o Android Keystore. O histórico
é consultado no PC. Quando a rede cai, os rascunhos e arquivos selecionados
continuam disponíveis e o app consulta os envios pendentes ao reconectar.
Desativar o acesso fecha o listener. Revogar a chave invalida o pareamento.

## Navegação

- **Conversa** tem acesso ao histórico e ao ditado. Toque no **+** junto ao
  campo para anexar, colar, capturar a tela do PC e ajustar o modo autônomo,
  a pesquisa profunda ou o pensamento. As opções ativas aparecem acima do
  campo. Digite `@` para buscar ferramentas e skills. Use **⋯** em uma mensagem
  para copiar Markdown ou ramificar.
- **Workspace** dá acesso direto a tarefas, projetos e resultados. Em **Mais**,
  ficam a caixa de entrada, lembretes, rotinas e memórias. Abra uma tarefa para ver plano, eventos,
  alterações, navegador e arquivos disponíveis. Use o seletor do Android para
  salvar resultados. A abertura de uma conversa pelo telefone preserva a
  conversa selecionada no desktop.
- **Computador** mostra conexão, serviços, modelo selecionado e estado real de
  carregamento. A biblioteca, os caminhos, ajustes detalhados de inferência e o
  cadastro de servidores MCP são administrados no desktop.

Em **Computador**, toque em **Acompanhar em segundo plano** e permita
notificações. A sessão informa aprovações, resultados de tarefas e lembretes no
Android enquanto a Verna está acessível. Toque no alerta para conferir o item,
ou em **Parar monitoramento** para encerrar. Após o limite imposto pelo Android,
abra o app para iniciar uma nova sessão. A caixa de entrada recupera resultados
de tarefas desde a última visita. A aprovação sempre passa pelo fluxo do PC.

Anexos aceitam até 25 MiB por arquivo. Resultados registrados podem ser salvos
até 100 MiB por arquivo. A prévia depende do formato e dos recursos do PC.

## Compilar e verificar

O WebView usa HTML e JavaScript empacotados. O Gradle copia do desktop as
bibliotecas de Markdown, sanitização, destaque de código e matemática. Uma
ponte Java com escopo fixo gerencia credenciais, rede, áudio, arquivos e
notificações do Android.

```powershell
$env:JAVA_HOME = 'C:\Program Files\Java\jdk-21.0.12.1'
$env:ANDROID_HOME = "$env:LOCALAPPDATA\Android\Sdk"
Push-Location android
.\gradlew.bat assembleDebug lintDebug
Pop-Location
.\.venv\Scripts\python.exe -m unittest tests.test_mobile_server tests.test_mobile_frontend tests.test_contextual_activity -v
```

Verifique a assinatura do APK gerado com `apksigner verify --print-certs`.
Instale a versão anterior em um emulador, faça o pareamento e instale a nova
com `adb install -r`. Confira conexão, rascunho e histórico após fechar e reabrir.
Em uma instalação atualizada, envie um arquivo em uma conversa de projeto,
acompanhe uma aprovação em segundo plano e abra o resultado no telefone.

## Matriz de capacidades

Ao alterar uma capacidade compartilhada, associe um teste do Android ou
registre a capacidade como exclusiva do desktop.

| Capacidade | Verificação |
| --- | --- |
| Pareamento, v1 e v2, versões antigas | Testes HTTP, UI e instalação sobre a versão 1.0 |
| Chat, pensamento, pesquisa e anexos | Teste HTTP com executor desktop real e geração simulada, recuperação após reinício do WebView |
| Histórico, busca e aprovação | Testes de conversa com mais de 200 chats, paginação, escopo e aprovação no PC ou Android |
| Tarefas, mudanças e resultados | Testes de atividade contextual e verificação no emulador de tarefa e prévia |
| Projetos, rotinas, lembretes, memórias e inbox | Operações da ponte sobre os mesmos dados do desktop |
| Voz, seletor de documentos e alertas | Verificação de Activity, permissões e serviço Android com APK instalado |
| Estilos e layouts do desktop, caminhos do host, ajustes avançados e configuração MCP | Desktop |

