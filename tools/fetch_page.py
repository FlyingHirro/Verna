"""
Tool: fetch_page

Baixa uma página web específica e extrai o texto principal, descartando
nav/menus/scripts/ads. Complementa o web_search: primeiro busca (snippets),
depois aprofunda com fetch_page num resultado específico.

Limitações conhecidas:
- Sites fortemente dependentes de JavaScript (conteúdo renderizado client-side)
  não vêm completos só com requests + bs4. Se o texto extraído vier vazio ou
  muito curto, provavelmente é esse o caso.
- Alguns sites bloqueiam user-agent de bot; usamos um header de navegador comum
  pra reduzir bloqueios bobos.

Segue o padrão single-tool (SCHEMA / run()) usado pelos outros tools da Verna.
"""

import re
import time
import io
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from tools.url_guard import safe_get
from tools import execution_control as execution

TIMEOUT = 8
MAX_CHARS = 6000  # limite pra não estourar o contexto do modelo

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )
}

# Tags que geralmente são ruído (menu, propaganda, scripts, etc.)
TAGS_PARA_REMOVER = [
    "script", "style", "nav", "header", "footer", "aside",
    "form", "iframe", "noscript", "svg", "button",
]

SCHEMA = {
    "type": "function",
    "function": {
        "name": "fetch_page",
        "description": (
            "Baixa uma página web específica (a partir de uma URL) e extrai o "
            "texto principal do conteúdo. Use quando um resultado do web_search "
            "precisar ser lido com mais profundidade do que o snippet oferece. "
            "Também aceita URLs diretas, sem exigir web_search prévio."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "URL completa da página a ser lida (ex: https://exemplo.com/artigo).",
                },
                "max_chars": {"type": "integer", "description": "Maximum text characters, 1000..15000; default 6000"},
            },
            "required": ["url"],
        },
    },
}


def _validar_url(url):
    return bool(re.match(r"^https?://", url or "", re.IGNORECASE))


def _extrair_texto_principal(soup):
    for tag in soup.find_all(TAGS_PARA_REMOVER):
        tag.decompose()

    # Tenta achar um contêiner de conteúdo mais provável primeiro.
    candidato = (
        soup.find("article")
        or soup.find("main")
        or soup.find(attrs={"role": "main"})
        or soup.body
    )

    if candidato is None:
        return ""

    texto_final = candidato.get_text("\n", strip=True)
    texto_final = re.sub(r"\n{3,}", "\n\n", texto_final).strip()
    return texto_final


def _falha(url, error):
    """Say why: the model must tell a wrong URL (404) from a block or a rate limit."""
    status = getattr(getattr(error, 'response', None), 'status_code', None)
    detail = f'HTTP {status}' if status else type(error).__name__
    reason = str(error).strip()
    if reason and (not status or str(status) not in reason):
        detail += f': {reason[:300]}'
    elif reason:
        detail = reason[:300]
    hint = ''
    if status in (401, 403, 429, 503):
        hint = ' The site refused automated access; try fetch_page_js or another source.'
    elif status == 404:
        hint = ' The page does not exist; check the URL or search again.'
    return f"Não foi possível acessar '{url}': {detail}.{hint}"


def run(args: dict) -> str:
    url = (args or {}).get("url", "")
    url = url.strip() if isinstance(url, str) else ""

    try:
        limite = max(1000, min(int((args or {}).get("max_chars") or MAX_CHARS), 15000))
    except (TypeError, ValueError):
        limite = MAX_CHARS

    if not _validar_url(url):
        return f"URL inválida: '{url}'. Deve começar com http:// ou https://."

    try:
        resp = safe_get(url, headers=HEADERS, timeout=TIMEOUT, stream=True)
    except requests.RequestException as e:
        return _falha(url, e)

    try:
        resp.raise_for_status()
        content_type = resp.headers.get("Content-Type", "")
        chunks, total, started = [], 0, time.monotonic()
        for chunk in resp.iter_content(65536):
            execution.check()
            total += len(chunk)
            if total > 10 * 1024 * 1024 or time.monotonic() - started > 30:
                return "Error: URL response exceeds 10 MB or 30 seconds"
            chunks.append(chunk)
        body = b"".join(chunks)
        final_url = resp.url
        if "application/pdf" in content_type:
            from pypdf import PdfReader
            text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(body)).pages[:30])
            return f"[URL: {final_url}]\n\n{text[:limite]}" + ('\n[truncated]' if len(text) > limite else '')
        if "text/html" not in content_type and "application/xhtml+xml" not in content_type:
            if content_type.startswith("text/") or any(t in content_type for t in ("json", "xml")):
                # requests assumes ISO-8859-1 for text/* without a charset, which
                # garbled UTF-8 Markdown/CSV/plain text.
                declared = 'charset=' in content_type.lower()
                text = body.decode((resp.encoding if declared else None) or 'utf-8', 'replace')
                return f"[URL: {final_url}]\n\n{text[:limite]}" + ('\n[truncated]' if len(text) > limite else '')
            return f"Error: binary content ({content_type}); use download_file."

        try:
            soup = BeautifulSoup(body, "html.parser")
        except Exception as e:
            return f"Erro ao interpretar o HTML de '{url}': {type(e).__name__}."
    except requests.RequestException as e:
        return _falha(url, e)
    finally:
        resp.close()

    titulo_tag = soup.find("title")
    titulo = titulo_tag.get_text(strip=True) if titulo_tag else ""

    links = []
    for link in soup.select("a[href]")[:40]:
        href = link.get("href")
        if not isinstance(href, str):
            continue
        target = urljoin(final_url, href)
        if target.startswith(("http://", "https://")):
            links.append(f"{link.get_text(' ', strip=True)[:100]}: {target}")
    texto = _extrair_texto_principal(soup)

    if not texto:
        return (
            f"A página '{url}' retornou pouco ou nenhum texto extraível "
            f"(provavelmente depende de JavaScript pra renderizar o conteúdo)."
        )

    if len(texto) > limite:
        texto = texto[:limite].rstrip() + "\n[truncated]"

    prefixo = f"[Título: {titulo}]\n" if titulo else ""
    return f"{prefixo}[URL: {final_url}]\n\n{texto}" + ("\n\n[Links]\n" + "\n".join(links) if links else "")


if __name__ == "__main__":
    import sys
    u = sys.argv[1] if len(sys.argv) > 1 else "https://rocm.docs.amd.com/en/docs-6.4.1/compatibility/compatibility-matrix.html"
    print(run({"url": u}))
