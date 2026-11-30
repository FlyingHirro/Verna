# Skills da Verna

Skills são procedimentos reutilizáveis, separados da personalidade e da harness.

- `/skills` lista as skills instaladas sem consultar o modelo.
- Digite `@` na caixa de mensagem para buscar e selecionar uma skill, junto das
  ferramentas. `@debug descreva o problema` ativa o procedimento para esse pedido.
- `/skill debug descreva o problema` também ativa uma skill explicitamente.
- Quando uma skill e uma ferramenta tiverem o mesmo nome, o menu usa
  `@skill:nome` para selecionar somente a skill.
- Também pode pedir normalmente: o modelo vê nomes/descrições e pode chamar
  `skills` com `action="read"` para carregar o procedimento antes de agir.

Crie `skills/nome/SKILL.md` ou `skills/nome.md`. O identificador aceita letras
minúsculas sem acentos, números, `_` e `-`, até 64 caracteres. Exemplo:

```markdown
---
description: Use when <situação>: <o que o procedimento faz>, em uma linha.
when: frase um, frase dois, phrase three
---
# Minha skill
1. Inspecione os dados necessários.
2. Execute o trabalho autorizado.
3. Verifique o resultado e entregue os arquivos.
```

O cabeçalho é opcional e lê três chaves de uma linha cada, sem YAML:

- `description:` até 200 caracteres; comece com "Use when ..." e diga quando usar,
  não como. É o que o modelo lê no catálogo.
- `when:` frases separadas por vírgula (até 24, acentos opcionais). Enquanto você
  digita, a Verna compara a mensagem com essas frases e mostra "Sugestão · nome"
  acima da caixa; "Ativar" acrescenta `@nome`. Código e comandos `/` são ignorados.
- `auto: true` faz a Verna ativar a skill sozinha quando uma frase corresponde, em
  qualquer canal (desktop, celular, Discord). Desligado por padrão.

 O catálogo mostra até 128 skills e relata arquivos inválidos.
Cada arquivo aceita até 24.000 caracteres UTF-8. Até quatro skills, somando 60.000
caracteres de instruções, podem estar ativas ao mesmo tempo; ativar outra libera a
usada há mais tempo (ler de novo uma skill ativa a marca como recente, então uma
skill coordenadora como `threejs-game-director` não sai antes das especialistas). Arquivos novos/alterados são descobertos no próximo pedido ou chamada
de ferramenta; não exigem reinstalação. Uma skill ativa editada no disco é
substituída pela versão nova no próximo pedido.

O catálogo usa descrições; o corpo só entra no contexto quando ativado. O fluxo
vale para chat e modo autônomo. Uma skill ativada continua ativa nas mensagens
seguintes até terminar: o modelo chama `skills` com `action="release"` quando o
fluxo acaba, ou você desativa com `/skill off nome`, `/skills off` ou o ✕ do chip
"Skill ativa" acima da caixa de mensagem. A ativação vale por conversa e não
sobrevive a reiniciar a aplicação. Agentes de equipe herdam o contexto do pai,
incluindo os procedimentos ativos.

As instruções entram na conversa no ponto em que a skill foi ativada (mensagem do
usuário ou resultado da ferramenta), nunca no prompt de sistema; assim o
llama.cpp reaproveita o cache do prompt em vez de reprocessar a conversa inteira.

As skills são confiadas somente a partir desta pasta da aplicação. Não são
carregadas de referências ou projetos arbitrários. Links que saiam desta pasta
são recusados. Arquivos auxiliares podem ser lidos usando o caminho da pasta da
skill retornado pela ferramenta. Scripts nunca são executados automaticamente.
Skills não concedem ferramentas, não ampliam permissões e não substituem as
confirmações, testes ou verificação da harness. Para criar/editar pelo chat,
peça explicitamente e use as ferramentas de arquivo existentes.

Novas skills aparecem ao reabrir o menu `@`; não é preciso reiniciar a aplicação.

A skill `create-tool` cria e atualiza ferramentas Python reutilizáveis. Ative com
`@create-tool` ou `/skill create-tool descreva a ferramenta`. O procedimento usa
um script auxiliar com validação e recarga no registro; a antiga ferramenta
`create_tool` foi removida. Scripts e ferramentas geradas mantêm as confirmações
normais de execução.
