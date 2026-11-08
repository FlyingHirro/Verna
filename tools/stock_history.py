"""
Tool: stock_history

Histórico de preços de uma ação. Existe especificamente pra substituir o
scraping frágil de páginas como Yahoo Finance / Nasdaq / investor relations
— essas páginas renderizam os dados via JavaScript e mudam de estrutura com
frequência, então fetch_page / fetch_page_js acabam entrando num loop de
tentativa-e-erro pra pedidos desse tipo.

Duas fontes, em cascata (mesmo padrão de fallback do web_search.py):
  1. Stooq — CSV público, sem API key.
  2. Yahoo Finance (chart API JSON não-oficial, mas amplamente usada) —
     fallback se a Stooq falhar ou bloquear.

Ambas exigem um header de User-Agent de navegador — sem isso, a Stooq
retorna 403 (bloqueia o UA padrão do requests). Isso já causou uma falha
real antes de eu adicionar o header aqui.

Retorna datas + preços de fechamento já prontos pra passar direto pro
create_chart (chart_generator.py) como labels/valores.

Segue o padrão single-tool (SCHEMA / run()) usado pelos outros tools da
Verna, pra ser auto-descoberto pelo tools/registry.py.
"""

import csv
import io
from datetime import datetime, timezone

import requests

STOOQ_URL = "https://stooq.com/q/d/l/"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"

TIMEOUT = 8

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )
}

SCHEMA = {
    "type": "function",
    "function": {
        "name": "stock_history",
        "description": (
            "Gets historical daily closing prices for a stock ticker (e.g. "
            "'NVDA', 'AAPL', 'MSFT') over the last N trading days. ALWAYS use "
            "this instead of fetch_page/fetch_page_js when the user wants stock "
            "price history or a stock price chart — financial sites render "
            "this data with JavaScript and are unreliable/slow to scrape. "
            "Returns data ready to hand directly to create_chart. If this tool "
            "returns an error, do NOT fall back to fetch_page/fetch_page_js for "
            "stock data — tell the user the data source is unavailable right now."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "symbol": {
                    "type": "string",
                    "description": "Stock ticker symbol, e.g. 'NVDA', 'AAPL', 'MSFT'.",
                },
                "dias": {
                    "type": "integer",
                    "description": "How many most recent trading days to return (default 30).",
                },
            },
            "required": ["symbol"],
        },
    },
}


def _range_yahoo(dias):
    # Yahoo só aceita alguns valores fixos de "range" — escolhe o menor que
    # ainda cobre o número de pregões pedido.
    if dias <= 5:
        return "5d"
    if dias <= 30:
        return "1mo"
    if dias <= 90:
        return "3mo"
    if dias <= 180:
        return "6mo"
    if dias <= 365:
        return "1y"
    return "2y"


def _buscar_stooq(symbol, dias):
    """Retorna (labels, valores) ou None se falhar por qualquer motivo."""
    ticker_stooq = f"{symbol.lower()}.us"

    try:
        resp = requests.get(
            STOOQ_URL,
            params={"s": ticker_stooq, "i": "d"},
            headers=HEADERS,
            timeout=TIMEOUT,
        )
        resp.raise_for_status()
    except requests.RequestException:
        return None

    texto = resp.text.strip()
    if not texto or texto.lower().startswith("n/a") or "," not in texto:
        return None

    try:
        linhas = list(csv.DictReader(io.StringIO(texto)))
    except csv.Error:
        return None

    if not linhas:
        return None

    linhas = linhas[-dias:]
    labels = [l.get("Date", "") for l in linhas]
    valores = []
    for l in linhas:
        try:
            valores.append(round(float(l["Close"]), 2))
        except (KeyError, ValueError, TypeError):
            valores.append(None)

    if all(v is None for v in valores):
        return None

    return labels, valores


def _buscar_yahoo(symbol, dias):
    """Retorna (labels, valores) ou None se falhar por qualquer motivo."""
    url = YAHOO_CHART_URL.format(symbol=symbol)

    try:
        resp = requests.get(
            url,
            params={"range": _range_yahoo(dias), "interval": "1d"},
            headers=HEADERS,
            timeout=TIMEOUT,
        )
        resp.raise_for_status()
        dados = resp.json()
    except (requests.RequestException, ValueError):
        return None

    resultado = (dados.get("chart") or {}).get("result")
    if not resultado:
        return None

    r0 = resultado[0]
    timestamps = r0.get("timestamp") or []
    quotes = ((r0.get("indicators") or {}).get("quote") or [{}])[0]
    closes = quotes.get("close") or []

    if not timestamps or not closes or len(timestamps) != len(closes):
        return None

    pares = [
        (ts, c) for ts, c in zip(timestamps, closes)
        if c is not None
    ]
    if not pares:
        return None

    pares = pares[-dias:]
    labels = [
        datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
        for ts, _ in pares
    ]
    valores = [round(float(c), 2) for _, c in pares]

    return labels, valores


def run(args: dict) -> str:
    args = args or {}
    symbol = str(args.get("symbol", "")).strip().upper()
    if not symbol:
        return "Nenhum símbolo de ação foi fornecido."

    try:
        dias = int(args.get("dias") or 30)
    except (TypeError, ValueError):
        dias = 30
    dias = max(1, min(dias, 365))

    resultado = _buscar_stooq(symbol, dias)
    fonte = "Stooq"

    if resultado is None:
        resultado = _buscar_yahoo(symbol, dias)
        fonte = "Yahoo Finance"

    if resultado is None:
        return (
            f"Não foi possível obter dados históricos para '{symbol}' (tentei "
            f"Stooq e Yahoo Finance). Verifique se o ticker está correto, ou "
            f"tente novamente em alguns minutos — pode ser bloqueio temporário "
            f"de uma das fontes."
        )

    labels, valores = resultado

    resumo = (
        f"{symbol} ({fonte}): {len(labels)} pregões, de {labels[0]} a {labels[-1]}. "
        f"Fechamento inicial {valores[0]}, fechamento final {valores[-1]}."
    )

    return (
        f"{resumo}\n\n"
        f"labels={labels}\n"
        f"valores={valores}\n\n"
        f"Use esses labels e valores diretamente na tool create_chart "
        f"(tipo='linha', titulo='{symbol} - últimos {len(labels)} pregões', "
        f"eixo_y='Preço (USD)')."
    )


if __name__ == "__main__":
    import sys
    s = sys.argv[1] if len(sys.argv) > 1 else "NVDA"
    print(run({"symbol": s}))