"""
Tool: compare_field_across_files

Versão generalizada de find_max_in_json_files: lê um campo de TODOS os
arquivos suportados de uma pasta numa única chamada — JSON, YAML, CSV/TSV,
ou texto puro (linhas 'campo: valor' / 'campo = valor') — e ranqueia, soma,
tira média ou conta, em vez de precisar de um read_file por arquivo.

Existe pra evitar o padrão que travou a análise da pasta de 44 materiais:
ler arquivo por arquivo esbarra no teto de rodadas de tool call por turno
(MAX_TOOL_ROUNDS no assistant.py) muito antes de terminar, sem nenhum
controle de quais arquivos já foram lidos.

Formatos suportados (detectados pela extensão):
  .json          -> um valor por arquivo (campo com notação de ponto, ex:
                     'properties.rhaFactor')
  .yaml / .yml   -> mesma coisa, requer PyYAML (pip install pyyaml)
  .csv / .tsv    -> um valor por LINHA (campo = nome da coluna); cada linha
                     vira um item próprio no ranking
  outros (texto) -> procura 'campo: valor' ou 'campo = valor' no texto, ou
                     um regex customizado se fornecido

Segurança: reaproveita a mesma restrição de pasta do file_search.py — só
lê dentro da pasta do usuário (RAIZ_PADRAO), nunca fora dela.

Segue o padrão single-tool (SCHEMA / run()) usado pelos outros tools da
Verna, pra ser auto-descoberto pelo tools/registry.py.
"""

import csv
import io
import json
import os
import re

try:
    import yaml
    _YAML_DISPONIVEL = True
except ImportError:
    _YAML_DISPONIVEL = False

RAIZ_PADRAO = os.path.expanduser("~")

MAX_ARQUIVOS = 500
LIMITE_PADRAO = 10

EXTENSOES_ESTRUTURADAS = {".json", ".yaml", ".yml", ".csv", ".tsv"}
EXTENSOES_IGNORADAS_POR_PADRAO = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".ico",
    ".exe", ".dll", ".zip", ".rar", ".7z", ".pdf", ".db", ".sqlite",
}

SCHEMA = {
    "type": "function",
    "function": {
        "name": "compare_field_across_files",
        "description": (
            "Reads a field from every supported file in a folder (JSON, YAML, "
            "CSV/TSV, or plain text with 'field: value' / 'field = value' lines) "
            "in one call, and ranks, sums, averages, or counts it. ALWAYS use "
            "this instead of calling read_file once per file when comparing or "
            "aggregating a field across many files in a folder — reading files "
            "one by one for this is slow and unreliable. Supports nested fields "
            "in JSON/YAML with dot notation, e.g. 'properties.rhaFactor'."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "pasta": {
                    "type": "string",
                    "description": "Full path to the folder containing the files.",
                },
                "campo": {
                    "type": "string",
                    "description": (
                        "Field/column/key to extract. Dot notation for nested "
                        "JSON/YAML fields, e.g. 'properties.rhaFactor'. Column "
                        "name for CSV/TSV. Key name for plain text 'key: value' lines."
                    ),
                },
                "operacao": {
                    "type": "string",
                    "enum": ["ranking", "soma", "media", "contagem"],
                    "description": "What to do with the collected values. Default 'ranking'.",
                },
                "ordem": {
                    "type": "string",
                    "enum": ["maior", "menor"],
                    "description": "Sort direction for 'ranking': 'maior' (default) or 'menor'.",
                },
                "limite": {
                    "type": "integer",
                    "description": "How many results to show in the ranking (default 10).",
                },
                "extensoes": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Optional list of extensions to restrict processing to, "
                        "e.g. ['.json']. If omitted, all supported files found "
                        "in the folder are processed."
                    ),
                },
                "regex": {
                    "type": "string",
                    "description": (
                        "Optional custom regex (with one capture group for the "
                        "number) to use on plain-text files instead of the "
                        "default 'campo: valor' pattern."
                    ),
                },
            },
            "required": ["pasta", "campo"],
        },
    },
}


def _pasta_segura(pasta):
    raiz = os.path.realpath(os.path.abspath(RAIZ_PADRAO))
    candidato = os.path.realpath(os.path.abspath(pasta))
    try:
        comum = os.path.commonpath([os.path.normcase(raiz), os.path.normcase(candidato)])
    except ValueError:
        return None
    if comum != os.path.normcase(raiz):
        return None
    return candidato


def _extrair_campo_aninhado(dados, caminho_campo):
    atual = dados
    for parte in caminho_campo.split("."):
        if not isinstance(atual, dict):
            return None, False

        if parte in atual:
            atual = atual[parte]
            continue

        # Match exato falhou — tenta case-insensitive antes de desistir.
        # Isso existe porque o modelo (ou o usuário) frequentemente escreve
        # o nome do campo com a capitalização "natural" (ex: 'rhafactor')
        # quando o JSON de verdade usa camelCase ('rhaFactor'). Sem isso, a
        # busca falha silenciosamente em TODOS os arquivos por um erro de
        # digitação bobo, sem nenhuma pista de que foi isso que aconteceu.
        parte_lower = parte.lower()
        chave_encontrada = next(
            (k for k in atual.keys() if isinstance(k, str) and k.lower() == parte_lower),
            None,
        )
        if chave_encontrada is None:
            return None, False
        atual = atual[chave_encontrada]

    return atual, True


def _campos_proximos(dados, caminho_campo):
    """
    Navega até o penúltimo nível do caminho pedido (mesma lógica tolerante
    a maiúsculas/minúsculas) e devolve as chaves disponíveis ali — usado só
    pra montar uma mensagem de erro útil quando o campo final não existe,
    em vez de simplesmente dizer 'não encontrado' sem contexto nenhum.
    """
    partes = caminho_campo.split(".")
    atual = dados

    for parte in partes[:-1]:
        if not isinstance(atual, dict):
            return None
        parte_lower = parte.lower()
        chave = next(
            (k for k in atual.keys() if isinstance(k, str) and k.lower() == parte_lower),
            None,
        )
        if chave is None:
            return None
        atual = atual[chave]

    if isinstance(atual, dict):
        return sorted(str(k) for k in atual.keys())
    return None


def _numero_valido(valor):
    return isinstance(valor, (int, float)) and not isinstance(valor, bool)


def _processar_json_yaml(caminho_completo, campo, carregador):
    with open(caminho_completo, "r", encoding="utf-8") as f:
        dados = carregador(f)

    valor, encontrado = _extrair_campo_aninhado(dados, campo)
    if not encontrado or not _numero_valido(valor):
        return [], False
    return [(None, valor)], True  # nome=None -> run() usa o nome do arquivo


def _processar_csv(caminho_completo, campo, delimitador):
    itens = []
    with open(caminho_completo, "r", encoding="utf-8", newline="") as f:
        leitor = csv.DictReader(f, delimiter=delimitador)
        primeira_coluna = leitor.fieldnames[0] if leitor.fieldnames else None

        for i, linha in enumerate(leitor):
            bruto = linha.get(campo)
            if bruto is None or str(bruto).strip() == "":
                continue
            try:
                valor = float(str(bruto).strip())
            except ValueError:
                continue

            nome_linha = linha.get(primeira_coluna) or f"linha {i + 1}"
            itens.append((str(nome_linha), valor))

    return itens, bool(itens)


def _processar_texto(caminho_completo, campo, regex_customizado):
    with open(caminho_completo, "r", encoding="utf-8", errors="replace") as f:
        texto = f.read()

    padrao = regex_customizado or rf"{re.escape(campo)}\s*[:=]\s*(-?\d+(?:\.\d+)?)"

    try:
        match = re.search(padrao, texto, re.IGNORECASE)
    except re.error:
        return [], False

    if not match:
        return [], False

    try:
        valor = float(match.group(1))
    except (IndexError, ValueError):
        return [], False

    return [(None, valor)], True


def run(args: dict) -> str:
    args = args or {}
    pasta = (args.get("pasta") or "").strip()
    campo = (args.get("campo") or "").strip()
    operacao = (args.get("operacao") or "ranking").strip().lower()
    ordem = (args.get("ordem") or "maior").strip().lower()
    regex_customizado = (args.get("regex") or "").strip() or None
    extensoes_filtro = args.get("extensoes")

    try:
        limite = max(1, min(int(args.get("limite") or LIMITE_PADRAO), 50))
    except (TypeError, ValueError):
        limite = LIMITE_PADRAO

    if not pasta:
        return "Nenhuma pasta foi fornecida."
    if not campo:
        return "Nenhum campo foi fornecido."
    if operacao not in ("ranking", "soma", "media", "contagem"):
        operacao = "ranking"
    if ordem not in ("maior", "menor"):
        ordem = "maior"

    caminho = _pasta_segura(pasta)
    if caminho is None:
        return "Pasta inválida: fora do escopo permitido de leitura."
    if not os.path.isdir(caminho):
        return f"Pasta não encontrada: {caminho}"

    try:
        entradas = sorted(os.listdir(caminho))
    except OSError as e:
        return f"Erro listando '{caminho}': {type(e).__name__}: {e}"

    if isinstance(extensoes_filtro, list) and extensoes_filtro:
        extensoes_permitidas = {e.lower() if e.startswith(".") else f".{e.lower()}" for e in extensoes_filtro}
        arquivos = [
            e for e in entradas
            if os.path.splitext(e)[1].lower() in extensoes_permitidas
            and os.path.isfile(os.path.join(caminho, e))
            and _pasta_segura(os.path.join(caminho, e)) is not None
        ]
    else:
        arquivos = [
            e for e in entradas
            if os.path.isfile(os.path.join(caminho, e))
            and os.path.splitext(e)[1].lower() not in EXTENSOES_IGNORADAS_POR_PADRAO
            and _pasta_segura(os.path.join(caminho, e)) is not None
        ]

    arquivos = arquivos[:MAX_ARQUIVOS]

    if not arquivos:
        return f"Nenhum arquivo processável encontrado em '{caminho}'."

    validos = []       # (nome_item, valor)
    sem_campo = []
    com_erro = []
    yaml_ignorados = 0

    for nome_arquivo in arquivos:
        caminho_completo = os.path.join(caminho, nome_arquivo)
        ext = os.path.splitext(nome_arquivo)[1].lower()
        nome_base = os.path.splitext(nome_arquivo)[0]

        try:
            if ext == ".json":
                itens, ok = _processar_json_yaml(caminho_completo, campo, json.load)
            elif ext in (".yaml", ".yml"):
                if not _YAML_DISPONIVEL:
                    yaml_ignorados += 1
                    continue
                itens, ok = _processar_json_yaml(caminho_completo, campo, yaml.safe_load)
            elif ext == ".csv":
                itens, ok = _processar_csv(caminho_completo, campo, ",")
            elif ext == ".tsv":
                itens, ok = _processar_csv(caminho_completo, campo, "\t")
            else:
                itens, ok = _processar_texto(caminho_completo, campo, regex_customizado)
        except (OSError, json.JSONDecodeError) as e:
            com_erro.append(f"{nome_arquivo} ({type(e).__name__})")
            continue
        except Exception as e:
            com_erro.append(f"{nome_arquivo} ({type(e).__name__})")
            continue

        if not ok:
            sem_campo.append(nome_arquivo)
            continue

        for nome_item, valor in itens:
            nome_final = nome_item if nome_item else nome_base
            validos.append((nome_final, valor))

    if not validos:
        detalhe_yaml = f" ({yaml_ignorados} .yaml/.yml ignorados — PyYAML não instalado)" if yaml_ignorados else ""

        dica = ""
        for nome_arquivo in arquivos:
            ext = os.path.splitext(nome_arquivo)[1].lower()
            if ext not in (".json", ".yaml", ".yml"):
                continue
            try:
                caminho_completo = os.path.join(caminho, nome_arquivo)
                with open(caminho_completo, "r", encoding="utf-8") as f:
                    amostra = json.load(f) if ext == ".json" else yaml.safe_load(f)
                campos = _campos_proximos(amostra, campo)
                if campos:
                    dica = (
                        f" Campos disponíveis em '{nome_arquivo}' no nível de "
                        f"'{campo.rsplit('.', 1)[0] if '.' in campo else '(raiz)'}': "
                        f"{', '.join(campos)}. Confira a grafia/maiúsculas e o caminho."
                    )
                break
            except Exception:
                continue

        return (
            f"Nenhum dos {len(arquivos)} arquivo(s) em '{caminho}' tem um valor "
            f"numérico pro campo '{campo}'. ({len(sem_campo)} sem o campo, "
            f"{len(com_erro)} com erro de leitura{detalhe_yaml}.){dica}"
        )

    valores_numericos = [v for _, v in validos]

    if operacao == "soma":
        partes = [f"Soma de '{campo}' em {len(validos)} item(ns): {round(sum(valores_numericos), 4)}"]
    elif operacao == "media":
        media = sum(valores_numericos) / len(valores_numericos)
        partes = [f"Média de '{campo}' em {len(validos)} item(ns): {round(media, 4)}"]
    elif operacao == "contagem":
        partes = [f"{len(validos)} item(ns) com valor numérico válido pro campo '{campo}'."]
    else:  # ranking
        validos.sort(key=lambda par: par[1], reverse=(ordem == "maior"))
        top = validos[:limite]
        linhas_ranking = [f"{i + 1}. {nome}: {valor}" for i, (nome, valor) in enumerate(top)]
        direcao = "maior" if ordem == "maior" else "menor"
        oposto = "menor" if ordem == "maior" else "maior"
        partes = [
            f"Campo '{campo}' — {len(validos)} valor(es) válido(s) encontrado(s) em "
            f"{len(arquivos)} arquivo(s), do {direcao} pro {oposto}:",
            "",
            *linhas_ranking,
        ]

    if sem_campo:
        partes.append("")
        partes.append(
            f"Sem o campo '{campo}' ({len(sem_campo)}): " + ", ".join(sem_campo[:15])
            + (", ..." if len(sem_campo) > 15 else "")
        )

    if com_erro:
        partes.append("")
        partes.append(
            f"Erro ao ler ({len(com_erro)}): " + ", ".join(com_erro[:15])
            + (", ..." if len(com_erro) > 15 else "")
        )

    if yaml_ignorados:
        partes.append("")
        partes.append(f"{yaml_ignorados} arquivo(s) .yaml/.yml ignorado(s) — PyYAML não instalado (pip install pyyaml).")

    return "\n".join(partes)


if __name__ == "__main__":
    import sys
    p = sys.argv[1] if len(sys.argv) > 1 else "."
    c = sys.argv[2] if len(sys.argv) > 2 else "value"
    print(run({"pasta": p, "campo": c}))
