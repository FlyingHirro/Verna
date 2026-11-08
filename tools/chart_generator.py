"""
Tool: create_chart

Gera um gráfico (barra, linha ou pizza) a partir de rótulos e valores
fornecidos, salva como PNG e devolve o caminho. Requer matplotlib.

Não abre o arquivo automaticamente — se o usuário quiser ver, a Verna pode
usar open_app no caminho retornado (tool já existente em system_control.py).
"""

import os
import math
import uuid
from datetime import datetime

try:
    import matplotlib
    matplotlib.use("Agg")  # backend sem GUI — evita travar sem display
    import matplotlib.pyplot as plt
    _MATPLOTLIB_DISPONIVEL = True
except ImportError:
    _MATPLOTLIB_DISPONIVEL = False

PASTA_GRAFICOS = os.path.join(
    os.path.expanduser("~"), "Desktop", "Verna", "charts"
)

TIPOS_SUPORTADOS = {"barra", "linha", "pizza"}

SCHEMA = {
    "type": "function",
    "function": {
        "name": "create_chart",
        "description": (
            "Creates a chart (bar, line, or pie) from labels and values and "
            "saves it as a PNG file. Use when the user asks to plot, chart, "
            "graph, or visualize some data."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "tipo": {
                    "type": "string",
                    "enum": ["barra", "linha", "pizza"],
                    "description": "Chart type: 'barra' (bar), 'linha' (line), or 'pizza' (pie).",
                },
                "titulo": {
                    "type": "string",
                    "description": "Chart title.",
                },
                "labels": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Labels for each data point (x-axis categories, or pie slice names); up to 500 points.",
                },
                "valores": {
                    "type": "array",
                    "items": {"type": "number"},
                    "description": "Finite numeric values, one per label, in the same order; up to 500 points.",
                },
                "eixo_x": {
                    "type": "string",
                    "description": "Optional x-axis label (ignored for pizza).",
                },
                "eixo_y": {
                    "type": "string",
                    "description": "Optional y-axis label (ignored for pizza).",
                },
            },
            "required": ["tipo", "titulo", "labels", "valores"],
        },
    },
}


MESES_ABREV = {
    1: "Jan", 2: "Fev", 3: "Mar", 4: "Abr", 5: "Mai", 6: "Jun",
    7: "Jul", 8: "Ago", 9: "Set", 10: "Out", 11: "Nov", 12: "Dez",
}


def _tentar_formatar_datas(labels):
    """
    Se todos os labels forem datas ISO (YYYY-MM-DD), reduz cada um ao nível
    de detalhe que realmente varia no conjunto inteiro, em vez de sempre
    mostrar a data completa:

      - mesmo ano E mesmo mês         -> só o dia            ("22")
      - mesmo ano, meses diferentes   -> dia + mês            ("22 Jul")
      - anos diferentes no período    -> dia + mês + ano      ("22 Jul 2026")

    Se qualquer label não for uma data ISO válida, devolve a lista original
    sem mexer — não vale a pena arriscar quebrar labels que não são datas
    (ex: categorias de barra/pizza).
    """
    datas = []
    for label in labels:
        try:
            datas.append(datetime.strptime(label, "%Y-%m-%d"))
        except (ValueError, TypeError):
            return labels  # não são todas datas ISO — não mexe em nada

    anos = {d.year for d in datas}
    meses = {(d.year, d.month) for d in datas}

    if len(anos) > 1:
        return [f"{d.day} {MESES_ABREV[d.month]} {d.year}" for d in datas]
    if len(meses) > 1:
        return [f"{d.day} {MESES_ABREV[d.month]}" for d in datas]
    return [str(d.day) for d in datas]


def _validar_dados(labels, valores):
    if not isinstance(labels, list) or not isinstance(valores, list):
        return "Nenhum labels/valores fornecidos como lista."

    if not labels or not valores:
        return "labels e valores não podem estar vazios."
    if len(labels) > 500:
        return "O gráfico aceita no máximo 500 pontos."

    if len(labels) != len(valores):
        return f"labels tem {len(labels)} item(ns) mas valores tem {len(valores)} — precisam ser do mesmo tamanho."

    valores_num = []
    for v in valores:
        if isinstance(v, bool):
            return f"Valor não numérico encontrado: {v!r}"
        try:
            numero = float(v)
        except (TypeError, ValueError):
            return f"Valor não numérico encontrado: {v!r}"
        if not math.isfinite(numero):
            return f"Valor precisa ser finito (recebido {v!r})."
        valores_num.append(numero)

    return valores_num


def run(args: dict) -> str:
    if not _MATPLOTLIB_DISPONIVEL:
        return "matplotlib não está instalado. Rode: pip install matplotlib"

    args = args or {}
    tipo = (args.get("tipo") or "").strip().lower()
    titulo = (args.get("titulo") or "").strip() or "Gráfico"
    labels = args.get("labels")
    valores = args.get("valores")
    eixo_x = args.get("eixo_x") or ""
    eixo_y = args.get("eixo_y") or ""

    if tipo not in TIPOS_SUPORTADOS:
        return f"Tipo de gráfico inválido: '{tipo}'. Use: {', '.join(sorted(TIPOS_SUPORTADOS))}"

    resultado = _validar_dados(labels, valores)
    if isinstance(resultado, str):
        return resultado  # foi uma mensagem de erro
    valores_num = resultado

    try:
        os.makedirs(PASTA_GRAFICOS, exist_ok=True)
    except OSError as e:
        return f"Não foi possível criar a pasta de gráficos: {type(e).__name__}: {e}"

    labels_exibidos = _tentar_formatar_datas(labels) if tipo in ("barra", "linha") else labels

    fig, ax = plt.subplots(figsize=(8, 5))

    try:
        if tipo == "barra":
            ax.bar(labels_exibidos, valores_num)
            if eixo_x:
                ax.set_xlabel(eixo_x)
            if eixo_y:
                ax.set_ylabel(eixo_y)
        elif tipo == "linha":
            ax.plot(labels_exibidos, valores_num, marker="o")
            if eixo_x:
                ax.set_xlabel(eixo_x)
            if eixo_y:
                ax.set_ylabel(eixo_y)
        elif tipo == "pizza":
            ax.pie(valores_num, labels=labels, autopct="%1.1f%%")
            ax.axis("equal")

        if tipo in ("barra", "linha"):
            plt.setp(ax.get_xticklabels(), rotation=45, ha="right")

        ax.set_title(titulo)
        fig.tight_layout()

        nome_arquivo = f"chart_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}.png"
        caminho = os.path.join(PASTA_GRAFICOS, nome_arquivo)
        fig.savefig(caminho, dpi=120)
    except Exception as e:
        return f"Erro gerando o gráfico: {type(e).__name__}: {e}"
    finally:
        plt.close(fig)

    return f"Gráfico salvo em {caminho}"


if __name__ == "__main__":
    print(run({
        "tipo": "barra",
        "titulo": "Teste",
        "labels": ["A", "B", "C"],
        "valores": [10, 25, 15],
        "eixo_x": "Categoria",
        "eixo_y": "Valor",
    }))
