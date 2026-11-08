# Skills da Verna

Skills são procedimentos reutilizáveis, separados da personalidade e da harness.

- `/skills` lista as skills instaladas sem consultar o modelo.
- `/skill depurar descreva o problema` ativa uma skill para esse pedido.
- Também pode pedir normalmente: o modelo vê nomes/descrições e pode chamar
  `skills` com `action="read"` para carregar o procedimento antes de agir.

Crie `skills/nome/SKILL.md` ou `skills/nome.md`. O identificador aceita letras
minúsculas sem acentos, números, `_` e `-`, até 64 caracteres. Exemplo:

```markdown
---
description: Quando usar este procedimento, em uma linha.
---
# Minha skill
1. Inspecione os dados necessários.
2. Execute o trabalho autorizado.
3. Verifique o resultado e entregue os arquivos.
```

O cabeçalho é opcional; apenas `description:` em uma linha é interpretado. Não há
dependência de YAML. O catálogo mostra até 32 skills e relata arquivos inválidos.
Cada arquivo aceita até 6.000 caracteres UTF-8. Até três skills, somando 12.000
caracteres de instruções, podem estar ativas no turno. Arquivos novos/alterados são
descobertos no próximo pedido ou chamada de ferramenta; não exigem reinstalação.

O catálogo usa descrições; o corpo só entra no contexto quando ativado. O fluxo
vale para chat e modo autônomo. A ativação não fica ligada permanentemente: o
pedido seguinte limpa as skills do turno anterior. Agentes de equipe herdam o
contexto do pai, incluindo os procedimentos ativos.

As skills são confiadas somente a partir desta pasta da aplicação. Não são
carregadas de referências ou projetos arbitrários. Links que saiam desta pasta
são recusados. Arquivos auxiliares podem ser lidos usando o caminho da pasta da
skill retornado pela ferramenta. Scripts nunca são executados automaticamente.
Skills não concedem ferramentas, não ampliam permissões e não substituem as
confirmações, testes ou verificação da harness. Para criar/editar pelo chat,
peça explicitamente e use as ferramentas de arquivo existentes.

Reinicie a Verna uma vez após instalar este suporte para registrar a nova ferramenta.
