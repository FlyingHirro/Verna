"""
Tool: download_file

Baixa um arquivo de uma URL e salva na pasta Downloads do usuário. Existe
pra pedidos tipo "baixa o instalador do Discord" — sem isso, a única forma
de "baixar" algo seria a Verna inventar/raspar algo com fetch_page, o que
não serve pra binários.

Decisões de segurança deliberadas:

  - Destino é SEMPRE a pasta Downloads do usuário. Não aceita um caminho de
    pasta arbitrário — só o nome do arquivo (opcional), igual RAIZ_PADRAO
    nas outras tools, mas ainda mais restrito (pasta única, não subárvore).

  - NUNCA abre, executa, ou roda o arquivo baixado. Isso é uma escolha de
    design, não uma limitação técnica: baixar é uma coisa, executar
    conteúdo de origem não confiável é outra, bem mais perigosa. Depois de
    salvar, só abre o Explorador de Arquivos com o item selecionado — igual
    apertar Ctrl+clique-com-o-botão-direito > "mostrar na pasta", nunca dá
    duplo-clique nele.

  - A checagem de que a URL realmente veio de um resultado de web_search
    nesta conversa (mesma lógica usada em fetch_page/fetch_page_js) é
    aplicada em assistant.py, em _executar_chamadas — não duplicada aqui.
    Isso impede a Verna de inventar/completar uma URL de download de
    memória (ex: um site de phishing parecido com o oficial).

  - assistant.py também trata download_file como ação que exige confirmação
    falada antes de rodar (mesmo grupo do open_app/run_command), e mantém
    um registro de todo arquivo baixado na sessão: se depois a Verna tentar
    abrir (via open_app) um arquivo com o mesmo nome de algo baixado nesta
    sessão, a confirmação vem com um aviso bem mais forte, avisando que
    aquele arquivo específico veio da internet e pode não ser confiável.

  - Sem checagem de extensão (o usuário pode querer baixar qualquer coisa,
    incluindo .exe de instaladores legítimos) — a defesa aqui é NUNCA abrir
    sozinha, não impedir o download em si.

Segue o padrão single-tool (SCHEMA / run()) usado pelas outras tools da
Verna, pra ser auto-descoberto pelo tools/registry.py.
"""

import mimetypes
import os
from tools.execution_control import check, OperationStopped
import re
import subprocess
import time
from urllib.parse import unquote, urlparse

import requests
from tools.url_guard import safe_get

PASTA_DOWNLOADS = os.path.join(os.path.expanduser("~"), "Downloads")

TIMEOUT_CONEXAO = 10
TIMEOUT_ENTRE_PACOTES = 30  # aborta se ficar mais que isso sem receber dados
MAX_SEGUNDOS_TOTAL = 600    # teto de tempo TOTAL do download (10 min), além do
# timeout por pacote acima — sem isso, um servidor que manda dados devagar
# mas continuamente (ex: 1 byte a cada 29s) nunca dispara o timeout entre
# pacotes e o download roda pra sempre, independente do tamanho do arquivo.
TAMANHO_CHUNK = 1024 * 256  # 256KB por pedaço

LIMITE_PADRAO_MB = 500
LIMITE_MAXIMO_MB = 5000  # teto absoluto — nem com limite_mb explícito passa disso

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )
}

_PADRAO_CONTENT_DISPOSITION = re.compile(r'filename\*?=["\']?(?:UTF-8\'\')?([^"\';]+)', re.IGNORECASE)
_CARACTERES_INVALIDOS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

SCHEMA = {
    "type": "function",
    "function": {
        "name": "download_file",
        "description": (
            "Downloads a file from a URL and saves it to the user's Downloads "
            "folder. Use when the user asks to download something specific "
            "(an installer, a document, an image file, etc.) — this is the "
            "ONLY way to actually save a downloadable file; fetch_page only "
            "extracts text and cannot save binaries. NEVER call this on a URL "
            "you invented or guessed — it must come from a real web_search "
            "result in this conversation (e.g. search for 'X official download "
            "page' first, then download from a URL that search actually "
            "returned). This tool NEVER opens or runs the downloaded file — "
            "it only saves it and shows it in File Explorer. Do not call "
            "open_app on the result unless the user explicitly asks you to "
            "open it, and expect a strong confirmation prompt if you do."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "Direct URL to the file to download.",
                },
                "nome_arquivo": {
                    "type": "string",
                    "description": (
                        "Optional filename to save as (e.g. 'DiscordSetup.exe'). "
                        "If omitted, the filename is derived from the URL or "
                        "server response. Any folder path in this is ignored — "
                        "files always go directly into Downloads."
                    ),
                },
                "limite_mb": {
                    "type": "integer",
                    "description": (
                        f"Optional max download size in MB (default {LIMITE_PADRAO_MB}, "
                        f"hard cap {LIMITE_MAXIMO_MB}). Raise this only if the user is "
                        "downloading something known to be large."
                    ),
                },
            },
            "required": ["url"],
        },
    },
}


def _sanitizar_nome(nome):
    nome = os.path.basename((nome or "").strip())
    nome = _CARACTERES_INVALIDOS.sub("_", nome)
    nome = nome.strip(" .")  # Windows não gosta de nome/extensão terminando em espaço/ponto
    if nome.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1, 10)], *[f"LPT{i}" for i in range(1, 10)]}:
        nome = "_" + nome
    return nome


def _nome_do_content_disposition(resposta):
    cd = resposta.headers.get("Content-Disposition", "")
    match = _PADRAO_CONTENT_DISPOSITION.search(cd)
    if match:
        return unquote(match.group(1).strip())
    return ""


def _nome_da_url(url):
    caminho = urlparse(url).path
    return unquote(os.path.basename(caminho))


def _resolver_nome_arquivo(url, nome_arquivo_pedido, resposta):
    if nome_arquivo_pedido:
        candidato = _sanitizar_nome(nome_arquivo_pedido)
        if candidato:
            return candidato

    candidato = _sanitizar_nome(_nome_da_url(url))
    if candidato and "." in candidato:
        return candidato

    candidato_cd = _sanitizar_nome(_nome_do_content_disposition(resposta))
    if candidato_cd:
        return candidato_cd

    if candidato:  # tinha nome mas sem extensão reconhecível
        return candidato

    content_type = (resposta.headers.get("Content-Type") or "").split(";")[0].strip()
    extensao = mimetypes.guess_extension(content_type) or ""
    return f"download{extensao}"


def _caminho_disponivel(pasta, nome_arquivo):
    """Se já existe um arquivo com esse nome, adiciona ' (1)', ' (2)' etc.
    antes da extensão — igual o comportamento padrão de navegadores, em vez
    de sobrescrever ou recusar."""
    base, ext = os.path.splitext(nome_arquivo)
    caminho = os.path.join(pasta, nome_arquivo)
    contador = 1

    while os.path.exists(caminho):
        caminho = os.path.join(pasta, f"{base} ({contador}){ext}")
        contador += 1

    return caminho


def _abrir_no_explorador(caminho):
    """Abre o Explorador de Arquivos com o item selecionado — NUNCA executa
    o arquivo. Equivalente a 'mostrar na pasta', não a dar duplo-clique."""
    try:
        subprocess.Popen(["explorer", f"/select,{caminho}"])
    except Exception:
        pass  # não crítico — o download já foi salvo de qualquer forma


def run(args: dict) -> str:
    args = args or {}
    url = (args.get("url") or "").strip()
    nome_arquivo_pedido = (args.get("nome_arquivo") or "").strip()

    if not url:
        return "Nenhuma URL foi fornecida."
    if not re.match(r"^https?://", url, re.IGNORECASE):
        return f"URL inválida: '{url}'. Deve começar com http:// ou https://."

    try:
        limite_mb = int(args.get("limite_mb") or LIMITE_PADRAO_MB)
    except (TypeError, ValueError):
        limite_mb = LIMITE_PADRAO_MB
    limite_mb = max(1, min(limite_mb, LIMITE_MAXIMO_MB))
    limite_bytes = limite_mb * 1024 * 1024

    try:
        os.makedirs(PASTA_DOWNLOADS, exist_ok=True)
    except OSError as e:
        return f"Não foi possível acessar a pasta Downloads: {type(e).__name__}: {e}"

    try:
        resposta = safe_get(
            url,
            headers=HEADERS,
            stream=True,
            timeout=(TIMEOUT_CONEXAO, TIMEOUT_ENTRE_PACOTES),
        )
        resposta.raise_for_status()
    except requests.RequestException as e:
        if 'resposta' in locals():
            resposta.close()
        return f"Não foi possível baixar '{url}': {type(e).__name__}: {e}"

    content_length = resposta.headers.get("Content-Length")
    if content_length:
        try:
            if int(content_length) > limite_bytes:
                resposta.close()
                return (
                    f"Arquivo recusado: o servidor informa {int(content_length) / (1024*1024):.1f}MB, "
                    f"acima do limite de {limite_mb}MB. Peça pra tentar de novo com um limite_mb maior "
                    f"se tiver certeza que quer baixar isso."
                )
        except ValueError:
            pass

    nome_arquivo = _resolver_nome_arquivo(url, nome_arquivo_pedido, resposta)
    caminho = _caminho_disponivel(PASTA_DOWNLOADS, nome_arquivo)

    baixado_bytes = 0
    inicio_download = time.monotonic()
    arquivo_criado = False
    try:
        with open(caminho, "xb") as f:
            arquivo_criado = True
            for pedaco in resposta.iter_content(chunk_size=TAMANHO_CHUNK):
                check()
                if not pedaco:
                    continue
                baixado_bytes += len(pedaco)
                if baixado_bytes > limite_bytes:
                    f.close()
                    os.remove(caminho)
                    return (
                        f"Download interrompido: passou de {limite_mb}MB sem terminar. "
                        f"Peça pra tentar de novo com um limite_mb maior se tiver certeza "
                        f"que quer baixar isso."
                    )
                if (time.monotonic() - inicio_download) > MAX_SEGUNDOS_TOTAL:
                    f.close()
                    os.remove(caminho)
                    return (
                        f"Download interrompido: passou de {MAX_SEGUNDOS_TOTAL}s de tempo "
                        f"total (mesmo recebendo dados aos poucos). Nada foi salvo."
                    )
                f.write(pedaco)
    except OperationStopped:
        if arquivo_criado and os.path.exists(caminho):
            os.remove(caminho)
        raise
    except requests.RequestException as e:
        if arquivo_criado and os.path.exists(caminho):
            try:
                os.remove(caminho)
            except OSError:
                pass
        return f"Erro durante o download de '{url}': {type(e).__name__}: {e}"
    except OSError as e:
        if arquivo_criado and os.path.exists(caminho):
            try:
                os.remove(caminho)
            except OSError:
                pass
        return f"Erro salvando o arquivo em '{caminho}': {type(e).__name__}: {e}"
    finally:
        resposta.close()

    if baixado_bytes == 0:
        os.remove(caminho)
        return f"'{url}' não retornou nenhum conteúdo pra salvar."

    _abrir_no_explorador(caminho)

    tamanho_mb = baixado_bytes / (1024 * 1024)
    content_type = (resposta.headers.get("Content-Type") or "").split(";")[0].strip()

    aviso_html = ""
    if content_type.startswith("text/html") and tamanho_mb < 1:
        aviso_html = (
            "\n\n⚠️ O conteúdo baixado parece ser uma página HTML (não um arquivo "
            "binário) — confira se a URL realmente aponta pro arquivo de download "
            "direto, e não pra uma página de destino/redirecionamento."
        )

    return (
        f"Salvo em: {caminho}\n"
        f"Tamanho: {tamanho_mb:.2f}MB | Tipo: {content_type or 'desconhecido'}\n"
        f"O Explorador de Arquivos foi aberto mostrando o arquivo. Ele NÃO foi "
        f"aberto/executado — só baixado e exibido.{aviso_html}"
    )


if __name__ == "__main__":
    import sys
    u = sys.argv[1] if len(sys.argv) > 1 else "https://example.com/favicon.ico"
    print(run({"url": u}))
