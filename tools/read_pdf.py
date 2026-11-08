"""
Tool: read_pdf

Extrai o texto de um arquivo PDF usando pypdf (Python puro, sem binário
externo). ALWAYS prefer this over fetch_page/fetch_page_js for local PDF
files — those tools are for web pages, not local files.

Também é usado internamente pela UI: quando o usuário anexa um .pdf numa
mensagem de chat, verna_core.py chama dispatch('read_pdf', ...) direto,
sem esperar o modelo decidir chamar a tool — o conteúdo já chega pronto no
contexto antes da primeira resposta.

Limitação conhecida: PDFs escaneados (imagem, sem camada de texto real)
não retornam texto extraível por aqui — extração de texto não é OCR.

Requer: pip install pypdf

Segue o padrão single-tool (SCHEMA / run()) usado pelos outros tools da
Verna, pra ser auto-descoberto pelo tools/registry.py.
"""

import os
from tools.tool_result import dumps

try:
    from pypdf import PdfReader
    _PYPDF_DISPONIVEL = True
except ImportError:
    _PYPDF_DISPONIVEL = False

MAX_CHARS = 6000
MAX_PAGINAS = 40

SCHEMA = {
    "type": "function",
    "function": {
        "name": "read_pdf",
        "description": (
            "Extracts and returns the text content of a local PDF file. Use "
            "when the user shares or references a PDF and wants its content "
            "read or summarized. ALWAYS use this instead of fetch_page/"
            "fetch_page_js for local PDF files. Scanned/image-only PDFs may "
            "return little or no text — that's a text-extraction limitation, "
            "not a bug; don't retry the same PDF expecting a different result."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Full path to the PDF file.",
                }
            },
            "required": ["path"],
        },
    },
}


def run(args: dict) -> str:
    if not _PYPDF_DISPONIVEL:
        return dumps("pypdf não está instalado. Rode: pip install pypdf", 'error')

    caminho = (args or {}).get("path", "")
    caminho = caminho.strip() if isinstance(caminho, str) else ""

    if not caminho:
        return dumps("Nenhum caminho de PDF foi fornecido.", 'error')
    if not os.path.isfile(caminho):
        return dumps(f"Arquivo não encontrado: {caminho}", 'error')
    if os.path.splitext(caminho)[1].lower() != ".pdf":
        return dumps(f"'{caminho}' não parece ser um arquivo .pdf.", 'error')

    try:
        leitor = PdfReader(caminho)
    except Exception as e:
        return dumps(f"Não foi possível abrir o PDF: {type(e).__name__}: {e}", 'error')

    if leitor.is_encrypted:
        try:
            if not leitor.decrypt(""):
                return dumps("O PDF está protegido por senha — não foi possível extrair o texto.", 'error')
        except Exception:
            return dumps("O PDF está protegido por senha — não foi possível extrair o texto.", 'error')

    partes = []
    total_paginas = len(leitor.pages)
    paginas_lidas = min(total_paginas, MAX_PAGINAS)

    for i in range(paginas_lidas):
        try:
            texto_pagina = (leitor.pages[i].extract_text() or "").strip()
        except Exception:
            texto_pagina = ""
        if texto_pagina:
            partes.append(texto_pagina)

    texto_final = "\n\n".join(partes).strip()

    if not texto_final:
        return dumps(
            f"O PDF '{os.path.basename(caminho)}' ({total_paginas} página(s)) não "
            f"retornou texto extraível — provavelmente é um PDF escaneado/imagem, "
            f"sem camada de texto.", 'incomplete'
        )

    truncado_por_tamanho = len(texto_final) > MAX_CHARS
    truncado_por_paginas = paginas_lidas < total_paginas

    if truncado_por_tamanho:
        texto_final = texto_final[:MAX_CHARS].rstrip() + "..."

    prefixo = f"[PDF: {os.path.basename(caminho)} — {total_paginas} página(s)"
    if truncado_por_paginas:
        prefixo += f", mostrando as primeiras {paginas_lidas}"
    prefixo += "]\n\n"

    sufixo = "\n\n[...conteúdo truncado]" if (truncado_por_tamanho or truncado_por_paginas) else ""

    return prefixo + texto_final + sufixo


if __name__ == "__main__":
    import sys
    p = sys.argv[1] if len(sys.argv) > 1 else ""
    print(run({"path": p}))
