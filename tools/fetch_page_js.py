"""
Tool: fetch_page_js

Igual ao fetch_page.py, mas carrega a página com um navegador headless
(Playwright/Chromium) antes de extrair o texto — ou seja, executa
JavaScript de verdade. Use quando fetch_page vier vazio ou incompleto:
sites SPA (React/Vue), dashboards, gráficos montados via JS, etc.

Custo: MUITO mais pesado que fetch_page (sobe um Chromium inteiro por
chamada — segundos em vez de milissegundos). Por isso é uma tool
separada, e não algo sempre ligado dentro do fetch_page. A ideia é: o
modelo tenta fetch_page primeiro, e só cai aqui se o resultado vier
claramente incompleto. O system prompt do assistant.py já reforça essa
ordem. Assim como fetch_page, aceita URLs diretas sem exigir web_search prévio.

Requer:
    pip install playwright beautifulsoup4
    playwright install chromium

Segue o padrão single-tool (SCHEMA / run()) usado pelos outros tools
da Verna, pra ser auto-descoberto pelo tools/registry.py.
"""

import re
from tools.url_guard import validate_public_url

TIMEOUT_MS = 15000
MAX_CHARS = 6000  # mesmo limite do fetch_page.py, pra não estourar o contexto

TAGS_PARA_REMOVER = ["script", "style", "noscript"]

try:
    from playwright.sync_api import sync_playwright
    _PLAYWRIGHT_DISPONIVEL = True
except ImportError:
    _PLAYWRIGHT_DISPONIVEL = False

try:
    from bs4 import BeautifulSoup
    _BS4_DISPONIVEL = True
except ImportError:
    _BS4_DISPONIVEL = False


SCHEMA = {
    "type": "function",
    "function": {
        "name": "fetch_page_js",
        "description": (
            "Carrega uma página web executando JavaScript, usando um navegador "
            "headless (Chromium). Só use isso quando fetch_page já tiver sido "
            "chamado na mesma URL e retornado vazio/curto demais (sinal de que "
            "o site é um SPA ou renderiza o conteúdo via JS). Mais lento que "
            "fetch_page — não use como primeira tentativa em uma página."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "URL completa da página a ser carregada.",
                },
                "espera_seletor": {
                    "type": "string",
                    "description": (
                        "Seletor CSS opcional pra esperar aparecer antes de "
                        "capturar o conteúdo (ex: '.chart-container'). Se "
                        "omitido, espera a rede ficar ociosa (networkidle)."
                    ),
                },
            },
            "required": ["url"],
        },
    },
}


def _validar_url(url):
    return bool(re.match(r"^https?://", url or "", re.IGNORECASE))


def _extrair_texto_principal(html):
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(TAGS_PARA_REMOVER):
        tag.decompose()

    candidato = (
        soup.find("article")
        or soup.find("main")
        or soup.find(attrs={"role": "main"})
        or soup.body
    )
    if candidato is None:
        return ""

    partes = []
    for el in candidato.find_all(["h1", "h2", "h3", "p", "li", "td", "span"]):
        texto = el.get_text(" ", strip=True)
        if texto:
            partes.append(texto)

    texto_final = "\n".join(partes)
    texto_final = re.sub(r"\n{3,}", "\n\n", texto_final).strip()
    return texto_final


def run(args: dict) -> str:
    if not _PLAYWRIGHT_DISPONIVEL:
        return "Playwright não está instalado. Rode: pip install playwright && playwright install chromium"
    if not _BS4_DISPONIVEL:
        return "beautifulsoup4 não está instalado. Rode: pip install beautifulsoup4"

    args = args or {}
    url = (args.get("url") or "").strip()
    espera_seletor = (args.get("espera_seletor") or "").strip() or None

    try:
        limite = max(1000, min(int(args.get("max_chars") or MAX_CHARS), 15000))
    except (TypeError, ValueError):
        limite = MAX_CHARS

    if not _validar_url(url):
        return f"URL inválida: '{url}'. Deve começar com http:// ou https://."
    erro_url = validate_public_url(url)
    if erro_url:
        return f"URL bloqueada: {erro_url}"

    titulo = ""
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(service_workers="block")
            page = context.new_page()
            try:
                def proteger_requisicao(route):
                    destino = route.request.url
                    if destino.lower().startswith("file:"):
                        route.abort()
                    elif destino.startswith(("http://", "https://")) and validate_public_url(destino):
                        route.abort()
                    else:
                        route.continue_()

                context.route("**/*", proteger_requisicao)
                if hasattr(context, "route_web_socket"):
                    # context.route never sees WebSockets: a page could otherwise
                    # reach ws://127.0.0.1 services the URL guard protects.
                    from tools.browser import BrowserWorker
                    context.route_web_socket("**/*", lambda socket: BrowserWorker._route_web_socket(socket))
                page.goto(url, timeout=TIMEOUT_MS, wait_until="domcontentloaded")

                if espera_seletor:
                    page.wait_for_selector(espera_seletor, timeout=TIMEOUT_MS)
                else:
                    try:
                        page.wait_for_load_state("networkidle", timeout=TIMEOUT_MS)
                    except Exception:
                        # Sites com polling/streaming constante nunca "sossegam" —
                        # segue com o que já carregou em vez de falhar aqui.
                        pass

                titulo = page.title()
                html = page.content()
            finally:
                browser.close()
    except Exception as e:
        return f"Não foi possível carregar '{url}' com navegador headless: {type(e).__name__}: {e}"

    texto = _extrair_texto_principal(html)

    if not texto or len(texto) < 80:
        return (
            f"A página '{url}' retornou pouco ou nenhum texto extraível mesmo "
            f"com JavaScript executado. Pode ser conteúdo em <canvas> (gráficos "
            f"desenhados como pixels, não texto) — nesse caso não dá pra extrair "
            f"via HTML; seria preciso a API de dados que o site consome internamente."
        )

    if len(texto) > limite:
        texto = texto[:limite].rstrip() + "..."

    prefixo = f"[Título: {titulo}]\n" if titulo else ""
    return f"{prefixo}[URL: {url}] (renderizado com JS)\n\n{texto}"


if __name__ == "__main__":
    import sys
    u = sys.argv[1] if len(sys.argv) > 1 else "https://example.com"
    print(run({"url": u}))
