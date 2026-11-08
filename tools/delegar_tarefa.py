"""
Tool: delegar_tarefa

Só o SCHEMA vive aqui, pro registry.py anunciar a tool ao modelo. A execução
real NÃO passa por run(): VernaCore._executar_chamadas intercepta o nome
'delegar_tarefa' e chama VernaCore._delegar(), porque rodar um sub-agente
precisa dos callbacks, do confirm e do cancelamento do core que está
conversando — coisas que um módulo de tool isolado não tem. (Isso também
evita import circular: verna_core importa tools.registry, e o sub-agente
importa verna_core.)

O run() abaixo só é alcançado fora do VernaCore — por exemplo pelo
assistant.py (voz/CLI), que não foi alterado. Se preferir que o modelo nem
veja a tool lá, filtre-a depois do import:
    TOOLS = [t for t in TOOLS if t["function"]["name"] != "delegar_tarefa"]
"""

SCHEMA = {
    "type": "function",
    "function": {
        "name": "delegar_tarefa",
        "description": (
            "Hands a multi-step job to a sub-agent that works in its own "
            "isolated context and returns only the result. Use it for: "
            "'pesquisa' (research that needs several web pages, e.g. 'deep "
            "search' requests), 'leitura' (reading many files / answering a "
            "question from files), 'escrita' (creating one or more files). "
            "The sub-agent CANNOT see this conversation: put every path, "
            "name and constraint it needs in 'instrucao'. Do NOT use it for "
            "simple one-call requests (a single search, one file read, "
            "weather, math)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "tipo": {
                    "type": "string",
                    "enum": ["pesquisa", "leitura", "escrita"],
                    "description": "Which kind of sub-agent to run.",
                },
                "instrucao": {
                    "type": "string",
                    "description": (
                        "Complete, self-contained instruction. For 'leitura', ask a "
                        "specific question (e.g. 'which file has the highest "
                        "rhaFactor?'), not 'summarize the folder'."
                    ),
                },
                "salvar_em": {
                    "type": "string",
                    "description": (
                        "Only for tipo='pesquisa'. Absolute path of a file (e.g. a .txt) "
                        "where the final report is saved by the system itself, so you "
                        "don't have to retype it. Use whenever the user asked for a file."
                    ),
                },
                "sobrescrever": {
                    "type": "boolean",
                    "description": "Only with salvar_em: allow overwriting an existing file. Default false.",
                },
                "profundidade": {
                    "type": "string",
                    "enum": ["normal", "profunda"],
                    "description": (
                        "Only for tipo='pesquisa'. 'profunda' (default): the topic is split "
                        "into several sections, each researched separately with its own "
                        "pages, then assembled; much more detailed but slower. Use 'normal' "
                        "only if the user explicitly wants a quick/short answer."
                    ),
                },
                "secoes": {
                    "type": "integer",
                    "description": "Only with profundidade='profunda': number of sections, 3 to 10 (default 6).",
                },
                "arquivo_referencia": {
                    "type": "string",
                    "description": (
                        "Only for tipo='escrita'. Absolute path of an existing JSON "
                        "whose key order/nesting every new JSON file must follow "
                        "(applied automatically on each write)."
                    ),
                },
                "arquivos_esperados": {
                    "type": "integer",
                    "description": (
                        "Only for tipo='escrita'. How many files must be written "
                        "before the sub-agent is allowed to finish."
                    ),
                },
            },
            "required": ["tipo", "instrucao"],
        },
    },
}


def run(args: dict) -> str:
    return (
        "delegar_tarefa só funciona dentro da interface da Verna (VernaCore). "
        "Neste modo, faça a tarefa passo a passo com as outras tools."
    )