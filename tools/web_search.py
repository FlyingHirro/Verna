"""
Tool: web_search

Busca na web com fallback em cascata:
  1. ddgs em modo "auto" (Bing, Google, Yahoo, DuckDuckGo...), sem chave de API.
  2. Wikipedia JSON API — fallback keyless, sem CAPTCHA, útil pra fatos
     enciclopédicos quando o ddgs falha ou não retorna nada.

Segue o padrão single-tool (SCHEMA / run()) usado pelos outros tools da Verna.
"""

import re

import requests

WIKIPEDIA_URL = "https://en.wikipedia.org/w/api.php"

WIKIPEDIA_TIMEOUT = 6

MAX_RESULTS = 5

SCHEMA = {
    "type": "function",
    "function": {
        "name": "web_search",
        "description": (
            "Busca informações atuais na web. Use para perguntas sobre eventos "
            "recentes, dados específicos, ou qualquer coisa que exija informação "
            "fora do conhecimento do modelo."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Termos de busca.",
                }
            },
            "required": ["query"],
        },
    },
}


def _buscar_wikipedia(query):
    """Fallback: busca na Wikipedia via API JSON pública (sem chave)."""
    try:
        resp = requests.get(
            WIKIPEDIA_URL,
            params={
                "action": "query",
                "list": "search",
                "srsearch": query,
                "format": "json",
                "srlimit": MAX_RESULTS,
            },
            timeout=WIKIPEDIA_TIMEOUT,
            headers={"User-Agent": "Verna-Assistant/1.0"},
        )
        resp.raise_for_status()
        dados = resp.json()
    except (requests.RequestException, ValueError):
        return None

    hits = dados.get("query", {}).get("search", [])
    if not hits:
        return None

    saida = []
    for item in hits[:MAX_RESULTS]:
        titulo = item.get("title", "")
        # snippet vem com tags HTML de highlight (<span class="searchmatch">)
        trecho = (
            item.get("snippet", "")
            .replace('<span class="searchmatch">', "")
            .replace("</span>", "")
        )
        url = f"https://en.wikipedia.org/wiki/{titulo.replace(' ', '_')}"
        saida.append({"titulo": titulo, "trecho": trecho, "url": url})

    return saida or None


def _formatar_resultados(fonte, resultados):
    linhas = [f"[Fonte: {fonte}]"]
    for r in resultados:
        linhas.append(f"- {r['titulo']}: {r['trecho']} ({r['url']})")
    return "\n".join(linhas)


def _buscar_duckduckgo(query):
    try:
        from ddgs import DDGS
        # "auto" spreads the query over several engines (Bing, Google, Yahoo, DuckDuckGo...),
        # so one engine refusing or returning nothing doesn't leave the search empty.
        hits = DDGS(timeout=12).text(query, max_results=MAX_RESULTS, backend="auto")
        return [{"titulo": x.get("title", ""), "trecho": x.get("body", ""), "url": x.get("href", "")} for x in hits]
    except Exception:
        return None


def run(args: dict) -> str:
    args = args or {}
    # O modelo às vezes confunde os parâmetros do web_search com os do
    # fetch_page e manda "url" em vez de "query". Aceitamos como fallback
    # em vez de simplesmente falhar silenciosamente.
    query = args.get("query") or args.get("q") or args.get("search") or args.get("url") or ""
    query = query.strip() if isinstance(query, str) else ""

    # Se veio algo parecido com URL, extrai só os termos úteis em vez de
    # jogar a URL inteira (com http://, barras etc.) pro motor de busca.
    if query.startswith(("http://", "https://")):
        query = re.sub(r"^https?://", "", query)
        query = re.sub(r"[/\-_.]+", " ", query).strip()

    if not query:
        return "Nenhum termo de busca foi fornecido."

    resultados = _buscar_duckduckgo(query)
    if resultados:
        return _formatar_resultados("Web (ddgs)", resultados)

    resultados = _buscar_wikipedia(query)
    if resultados:
        return _formatar_resultados("Wikipedia", resultados)

    return f"Nenhum resultado encontrado para '{query}' (busca web indisponível ou sem resultados; Wikipedia sem correspondência)."
