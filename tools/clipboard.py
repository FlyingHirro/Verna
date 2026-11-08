"""
Tool: clipboard

Lê ou escreve na área de transferência do Windows via pyperclip.

Requer: pip install pyperclip
"""

try:
    import pyperclip
except ImportError:
    pyperclip = None

SCHEMA = {
    "type": "function",
    "function": {
        "name": "clipboard",
        "description": (
            "Lê o conteúdo atual da área de transferência (clipboard) ou "
            "escreve um novo texto nela. Use 'ler' quando o usuário pedir "
            "pra ver o que copiou, ou 'escrever' quando pedir pra copiar "
            "algo específico."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "acao": {
                    "type": "string",
                    "enum": ["ler", "escrever"],
                    "description": "Se é pra ler o clipboard atual ou escrever um novo valor nele.",
                },
                "texto": {
                    "type": "string",
                    "description": "Texto a escrever no clipboard. Obrigatório só quando acao='escrever'.",
                },
            },
            "required": ["acao"],
        },
    },
}

MAX_CHARS_LEITURA = 1500  # não faz sentido falar um clipboard gigante em voz


def run(args: dict) -> str:
    if pyperclip is None:
        return "pyperclip não está instalado. Rode: pip install pyperclip"

    args = args or {}
    acao = (args.get("acao") or "").strip().lower()

    if acao == "ler":
        try:
            conteudo = pyperclip.paste()
        except Exception as e:
            return f"Não foi possível ler o clipboard: {type(e).__name__}"

        if not conteudo:
            return "O clipboard está vazio."

        if len(conteudo) > MAX_CHARS_LEITURA:
            conteudo = conteudo[:MAX_CHARS_LEITURA].rstrip() + "... (truncado)"

        return conteudo

    if acao == "escrever":
        texto = args.get("texto", "")
        if not isinstance(texto, str):
            return "Nenhum texto foi fornecido pra escrever no clipboard."

        try:
            pyperclip.copy(texto)
        except Exception as e:
            return f"Não foi possível escrever no clipboard: {type(e).__name__}"

        return f"Copiado para o clipboard: {texto[:100]}"

    return "Ação inválida. Use 'ler' ou 'escrever'."


if __name__ == "__main__":
    print(run({"acao": "ler"}))
