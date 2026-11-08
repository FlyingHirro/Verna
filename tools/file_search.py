"""
Tool: file_search

Busca arquivos por nome (substring, case-insensitive) dentro de uma pasta
raiz limitada — por padrão, a pasta do usuário. Isso evita a Verna
vasculhar o disco inteiro sem controle.

Segurança: RAIZ_PADRAO restringe a busca. Se o usuário pedir uma pasta
fora dela, a busca é recusada em vez de expandir o escopo livremente.
"""

import os

# Ajuste isso pro seu usuário se necessário. Por padrão, restringe a busca
# à pasta do usuário inteira (ainda assim bem mais seguro que o disco todo).
RAIZ_PADRAO = os.path.expanduser("~")

MAX_RESULTADOS = 20
MAX_ARQUIVOS_VARRIDOS = 50_000  # trava de segurança contra pastas gigantes
PASTAS_IGNORADAS = {
    "node_modules", "__pycache__", ".git", ".venv", "venv",
    "$RECYCLE.BIN", "System Volume Information",
}

SCHEMA = {
    "type": "function",
    "function": {
        "name": "file_search",
        "description": (
            "Busca arquivos pelo nome (ou parte do nome) dentro da pasta do "
            "usuário. Use quando o usuário pedir pra achar um arquivo, tipo "
            "'onde está aquele arquivo de configuração' ou 'acha o assistant.py'."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "nome": {
                    "type": "string",
                    "description": "Nome ou parte do nome do arquivo a buscar (ex: 'assistant.py', 'relatorio').",
                },
                "pasta": {
                    "type": "string",
                    "description": (
                        "Subpasta específica dentro da pasta do usuário pra restringir a "
                        "busca (ex: 'Desktop\\\\Verna'). Opcional — se omitido, busca em tudo."
                    ),
                },
            },
            "required": ["nome"],
        },
    },
}


def _raiz_segura(subpasta):
    """Garante que a busca não escape de RAIZ_PADRAO, mesmo com um path
    tipo '..\\..\\..' passado pelo modelo."""
    raiz = os.path.realpath(os.path.abspath(RAIZ_PADRAO))
    if not subpasta:
        return raiz

    candidato = os.path.realpath(os.path.abspath(os.path.join(raiz, subpasta)))
    try:
        comum = os.path.commonpath([os.path.normcase(raiz), os.path.normcase(candidato)])
    except ValueError:
        return None
    if comum != os.path.normcase(raiz):
        return None  # tentativa de escapar da raiz permitida

    return candidato


def _relevancia(nome_arquivo_lower, termo):
    stem, _, ext = nome_arquivo_lower.rpartition(".")
    stem = stem or nome_arquivo_lower  # arquivo sem extensão

    if stem == termo:
        return 0  # nome exato (ignorando extensão) — melhor caso
    if stem.startswith(termo):
        return 1
    if termo in stem:
        return 2
    return 3  # só bateu em alguma outra parte (raro, dado o filtro anterior)


def run(args: dict) -> str:
    args = args or {}
    nome = (args.get("nome") or "").strip().lower()

    if not nome:
        return "Nenhum nome de arquivo foi fornecido pra buscar."

    raiz = _raiz_segura(args.get("pasta"))
    if raiz is None:
        return "Pasta inválida: fora do escopo permitido de busca."
    if not os.path.isdir(raiz):
        return f"Pasta não encontrada: {raiz}"

    candidatos = []
    varridos = 0
    truncado = False

    for atual, subpastas, arquivos in os.walk(raiz):
        subpastas[:] = [d for d in subpastas if d not in PASTAS_IGNORADAS]

        for arq in arquivos:
            varridos += 1
            if varridos > MAX_ARQUIVOS_VARRIDOS:
                truncado = True
                break

            arq_lower = arq.lower()
            if nome in arq_lower:
                caminho_arquivo = os.path.join(atual, arq)
                # Não exponha links simbólicos que apontem para fora da raiz.
                if _raiz_segura(caminho_arquivo) is not None:
                    candidatos.append((caminho_arquivo, _relevancia(arq_lower, nome)))

        if truncado:
            break

    if not candidatos:
        return f"Nenhum arquivo encontrado com '{nome}' em {raiz}."

    # Ordena pelos mais relevantes primeiro (nome exato > prefixo > contém),
    # em vez de simplesmente devolver os primeiros que o os.walk encontrou.
    candidatos.sort(key=lambda c: c[1])
    resultados = [caminho for caminho, _ in candidatos[:MAX_RESULTADOS]]

    saida = "\n".join(resultados)
    if len(candidatos) > MAX_RESULTADOS:
        saida += f"\n... e mais {len(candidatos) - MAX_RESULTADOS} resultado(s) menos relevante(s)"
    if truncado:
        saida += "\n(busca interrompida: pasta grande demais, resultado pode estar incompleto)"

    return saida


if __name__ == "__main__":
    import sys
    termo = sys.argv[1] if len(sys.argv) > 1 else "assistant"
    print(run({"nome": termo}))
