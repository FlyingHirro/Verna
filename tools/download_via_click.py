"""
Tool: download_via_click

Complementa download_file/fetch_page_js pro caso descrito na sessão do
Roblox: a página carrega via JS (fetch_page_js já resolve isso) e mostra um
botão de download, mas o link do arquivo NUNCA aparece no HTML — só é
gerado/disparado quando o botão é clicado de verdade (JS on-click, endpoint
assinado, redirect condicional, etc). Nesse caso, download_file numa URL
"adivinhada" a partir da página só baixa o próprio HTML (foi exatamente
isso que aconteceu), porque não existe um arquivo real por trás daquela URL.

Esta tool abre a página com um navegador headless (Playwright/Chromium),
clica no elemento indicado, e captura o download que o PRÓPRIO NAVEGADOR
dispara em resposta ao clique — sem precisar nunca extrair/adivinhar uma
URL de arquivo do HTML. É o "simular clique" que a Verna sugeriu tentar
depois, na sessão anterior.

Quando usar (ordem esperada, reforçada no system prompt):
  1. web_search encontra a página oficial.
  2. fetch_page (ou fetch_page_js se o primeiro vier vazio) carrega a
     página e confirma que existe um botão/link de download, mas nenhuma
     URL de arquivo direta aparece no HTML.
  3. SÓ ENTÃO download_via_click, passando a URL da página e um seletor
     CSS (Playwright aceita ':has-text()' nativamente, ex:
     "a:has-text('Download')" ou "#download-btn") apontando pro elemento
     a clicar.

Reaproveita as mesmas convenções de segurança do download_file.py:
  - Sempre salva em Downloads (nunca aceita pasta arbitrária).
  - NUNCA abre/executa o arquivo baixado — só mostra no Explorador.
  - Limite de tamanho (mesmo padrão/teto do download_file.py).
  - Faz parte do mesmo grupo de tools que exigem confirmação antes de
    rodar (tools/registry.py: requer_confirmacao) e do guard de URL que exige
    que a URL tenha vindo de um web_search real nesta conversa
    (_TOOLS_COM_GUARD_DE_URL em verna_core.py) — ambos precisam incluir
    "download_via_click" pra essas proteções realmente valerem aqui
    também, não só em download_file.

Requer:
    pip install playwright
    playwright install chromium

Segue o padrão single-tool (SCHEMA / run()) usado pelas outras tools da
Verna, pra ser auto-descoberto pelo tools/registry.py.
"""

import os
import re

from tools import download_file  # reaproveita sanitização de nome, pasta
                                   # de Downloads, dedupe de caminho e o
                                   # "abrir no Explorador" — mesma lógica,
                                   # não duplicada aqui.
from tools.url_guard import validate_public_url

try:
    from playwright.sync_api import sync_playwright
    _PLAYWRIGHT_DISPONIVEL = True
except ImportError:
    _PLAYWRIGHT_DISPONIVEL = False

TIMEOUT_PAGINA_MS = 15000
TIMEOUT_DOWNLOAD_MS = 30000  # clique pode levar um tempo pra disparar o
# download de verdade (endpoint assinado sendo gerado, redirect, etc) —
# mais generoso que o timeout de carregamento de página.

LIMITE_PADRAO_MB = download_file.LIMITE_PADRAO_MB
LIMITE_MAXIMO_MB = download_file.LIMITE_MAXIMO_MB

SCHEMA = {
    "type": "function",
    "function": {
        "name": "download_via_click",
        "description": (
            "Opens a page with a headless browser, clicks a specific element "
            "on it, and captures the file download that click triggers. ONLY "
            "use this after fetch_page/fetch_page_js already loaded the page "
            "and confirmed there's a download button/link visible, but NO "
            "direct file URL exists in the page's HTML — that's the signal "
            "download_file can't be used directly (it would just save the "
            "HTML page itself, not the real file). Requires 'seletor', a CSS "
            "selector identifying exactly which element to click (Playwright "
            "syntax, e.g. \"a:has-text('Download')\" or \"#download-btn\"). "
            "Same rules as download_file: url must come from a real "
            "web_search result in this conversation, saves only to the "
            "user's Downloads folder, and NEVER opens/runs the downloaded file."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "Full URL of the page containing the download button/link.",
                },
                "seletor": {
                    "type": "string",
                    "description": (
                        "CSS selector (Playwright syntax) for the element to click "
                        "to start the download, e.g. \"a:has-text('Download')\", "
                        "\"button#download\", \".btn-download\". To try several "
                        "candidate elements in one go, separate them with a COMMA "
                        "(standard CSS selector list, e.g. "
                        "\".btn-download, .main-action-button, a[rel='download']\") "
                        "— the first one found on the page will be clicked. NEVER "
                        "join alternatives with the English word 'or': CSS has no "
                        "such operator, and the browser will silently parse 'or' as "
                        "a (nonexistent) HTML tag name, making the whole selector "
                        "match nothing and just time out with no useful error."
                    ),
                },
                "nome_arquivo": {
                    "type": "string",
                    "description": (
                        "Optional filename to save as. If omitted, uses the "
                        "filename the browser itself suggests for the download."
                    ),
                },
                "limite_mb": {
                    "type": "integer",
                    "description": (
                        f"Optional max download size in MB (default {LIMITE_PADRAO_MB}, "
                        f"hard cap {LIMITE_MAXIMO_MB})."
                    ),
                },
            },
            "required": ["url", "seletor"],
        },
    },
}


def _validar_url(url):
    return bool(re.match(r"^https?://", url or "", re.IGNORECASE))


def _com_visible(seletor):
    """Adiciona ':visible' (extensão do Playwright) a cada alternativa de
    um seletor separado por vírgula, pra filtrar cópias escondidas do mesmo
    elemento (comum em layouts responsivos). Não duplica se já tiver
    ':visible' em alguma parte."""
    partes = [p.strip() for p in seletor.split(",") if p.strip()]
    if not partes:
        return seletor

    partes_filtradas = [
        p if ":visible" in p else f"{p}:visible"
        for p in partes
    ]
    return ", ".join(partes_filtradas)


def run(args: dict) -> str:
    if not _PLAYWRIGHT_DISPONIVEL:
        return "Playwright não está instalado. Rode: pip install playwright && playwright install chromium"

    args = args or {}
    url = (args.get("url") or "").strip()
    seletor = (args.get("seletor") or "").strip()
    nome_arquivo_pedido = (args.get("nome_arquivo") or "").strip()

    if not _validar_url(url):
        return f"URL inválida: '{url}'. Deve começar com http:// ou https://."
    erro_url = validate_public_url(url)
    if erro_url:
        return f"URL bloqueada: {erro_url}"
    if not seletor:
        return "Nenhum seletor foi fornecido — informe qual elemento clicar pra disparar o download."

    # Rede de segurança: mesmo com a descrição do schema pedindo vírgula,
    # um modelo menor pode escrever "or" (palavra inglesa) entre seletores
    # em vez de vírgula. CSS não tem esse operador — o navegador interpreta
    # "or" como nome de tag inexistente, e o seletor inteiro passa a não
    # bater com nada (timeout silencioso, sem erro de sintaxe). Normaliza
    # isso ANTES de mandar pro Playwright, em vez de depender só do modelo
    # seguir a instrução certo.
    seletor_tinha_or_literal = bool(re.search(r"\s+or\s+", seletor, re.IGNORECASE))
    seletor = re.sub(r"\s+or\s+", ", ", seletor, flags=re.IGNORECASE)

    try:
        limite_mb = int(args.get("limite_mb") or LIMITE_PADRAO_MB)
    except (TypeError, ValueError):
        limite_mb = LIMITE_PADRAO_MB
    limite_mb = max(1, min(limite_mb, LIMITE_MAXIMO_MB))
    limite_bytes = limite_mb * 1024 * 1024

    try:
        os.makedirs(download_file.PASTA_DOWNLOADS, exist_ok=True)
    except OSError as e:
        return f"Não foi possível acessar a pasta Downloads: {type(e).__name__}: {e}"

    caminho = None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context()
            def proteger_requisicao(route):
                destino = route.request.url
                if destino.lower().startswith("file:"):
                    route.abort()
                elif destino.startswith(("http://", "https://")) and validate_public_url(destino):
                    route.abort()
                else:
                    route.continue_()

            context.route("**/*", proteger_requisicao)
            page = context.new_page()

            try:
                page.goto(url, timeout=TIMEOUT_PAGINA_MS, wait_until="domcontentloaded")

                # Sites responsivos frequentemente duplicam o mesmo botão
                # (mobile/tablet/desktop) escondendo as cópias extras via
                # CSS — foi exatamente esse o caso do Roblox ('Download
                # Windows App' aparecia 4x no texto renderizado). Se o
                # seletor bater primeiro numa cópia escondida, o clique
                # fica esperando pra sempre ela ficar visível. Por isso,
                # se a primeira tentativa (seletor como veio) expirar,
                # tenta de novo automaticamente filtrando só elementos
                # REALMENTE visíveis (':visible' é uma extensão do motor
                # de seletores do Playwright, não CSS padrão) — sem
                # depender do modelo saber escrever esse detalhe sozinho.
                seletor_visivel = _com_visible(seletor)
                tentativas_seletor = [seletor]
                if seletor_visivel != seletor:
                    tentativas_seletor.append(seletor_visivel)

                download = None
                erro_final = None
                for indice, tentativa in enumerate(tentativas_seletor):
                    try:
                        with context.expect_event("download", timeout=TIMEOUT_DOWNLOAD_MS) as download_info:
                            page.click(tentativa, timeout=TIMEOUT_PAGINA_MS)
                        download = download_info.value
                        break
                    except Exception as e:
                        erro_final = e
                        continue

                if download is None:
                    dica_or = (
                        " (a palavra 'or' no seletor foi automaticamente trocada por "
                        "vírgula antes de tentar — se ainda assim falhou, confira se os "
                        "seletores individuais realmente existem na página)"
                        if seletor_tinha_or_literal else ""
                    )
                    dica_visivel = (
                        f" Também tentei filtrando só elementos visíveis "
                        f"('{seletor_visivel}') e ainda assim não disparou."
                        if len(tentativas_seletor) > 1 else ""
                    )
                    return (
                        f"Cliquei em '{seletor}' mas nenhum download foi disparado em "
                        f"{TIMEOUT_DOWNLOAD_MS // 1000}s ({type(erro_final).__name__}){dica_or}."
                        f"{dica_visivel} Pode ser que o site precise de mais alguma "
                        f"interação antes de liberar o arquivo, ou que nenhuma das cópias "
                        f"desse elemento na página esteja realmente clicável."
                    )

                # CRÍTICO: save_as() precisa da conexão com o navegador ainda
                # viva pra copiar o arquivo do local temporário de download —
                # por isso roda AQUI DENTRO, antes do context/browser fechar
                # no finally logo abaixo. Chamar save_as() depois de fechar
                # tudo (como estava antes) falha com "Event loop is closed! "
                # "Is Playwright already stopped?" — foi exatamente esse o
                # bug: o download disparava certo, mas nunca era salvo.
                nome_arquivo = (
                    download_file._sanitizar_nome(nome_arquivo_pedido)
                    or download_file._sanitizar_nome(download.suggested_filename)
                    or "download"
                )
                caminho = download_file._caminho_disponivel(download_file.PASTA_DOWNLOADS, nome_arquivo)

                try:
                    download.save_as(caminho)
                except Exception as e:
                    caminho = None
                    return f"O download foi disparado mas não foi possível salvá-lo: {type(e).__name__}: {e}"
            finally:
                context.close()
                browser.close()
    except Exception as e:
        return f"Não foi possível carregar '{url}' com navegador headless: {type(e).__name__}: {e}"

    if not os.path.exists(caminho) or os.path.getsize(caminho) == 0:
        return f"'{url}' disparou um download mas nada foi salvo em '{caminho}'."

    tamanho_bytes = os.path.getsize(caminho)
    if tamanho_bytes > limite_bytes:
        os.remove(caminho)
        return (
            f"Arquivo recusado: {tamanho_bytes / (1024*1024):.1f}MB, acima do limite de "
            f"{limite_mb}MB. Peça pra tentar de novo com um limite_mb maior se tiver "
            f"certeza que quer baixar isso."
        )

    download_file._abrir_no_explorador(caminho)

    tamanho_mb = tamanho_bytes / (1024 * 1024)
    return (
        f"Salvo em: {caminho}\n"
        f"Tamanho: {tamanho_mb:.2f}MB\n"
        f"O Explorador de Arquivos foi aberto mostrando o arquivo. Ele NÃO foi "
        f"aberto/executado — só baixado (via clique simulado) e exibido."
    )


if __name__ == "__main__":
    import sys
    u = sys.argv[1] if len(sys.argv) > 1 else "https://example.com"
    s = sys.argv[2] if len(sys.argv) > 2 else "a"
    print(run({"url": u, "seletor": s}))
