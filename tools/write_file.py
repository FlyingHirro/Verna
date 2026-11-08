"""
Tool: write_file

Escreve conteúdo em um arquivo (JSON ou texto puro) dentro da pasta do
usuário. É o par oposto do read_file: read_file lê, write_file cria ou
atualiza.

Aceita o conteúdo de dois jeitos:
  - "dados": um objeto/array JSON de verdade (nativo do tool call, não uma
    string escapada) — a tool serializa com indentação. Prefira isso pra
    arquivos .json: evita o modelo ter que escapar aspas dentro de uma
    string de argumento, que é frágil e mais fácil de sair truncado/quebrado
    (foi exatamente esse tipo de problema que já aconteceu com create_chart
    e argumentos JSON grandes).
  - "conteudo": uma string de texto pura, pra qualquer outro formato
    (.txt, .md, .csv...) ou quando o JSON já vem pronto como string.

Para JSON, a ordem das chaves pode ser herdada de um arquivo de referência:
  - passe "reference_path" apontando para um JSON existente;
  - ao sobrescrever um JSON existente, o próprio arquivo de destino vira
    referência automaticamente se reference_path não for informado.
A reordenação é feita em Python, recursivamente, antes do json.dumps().

Segurança:
  - Só escreve dentro da pasta do usuário (RAIZ_PADRAO), mesma restrição
    do file_search.py / compare_field_across_files.py.
  - RECUSA sobrescrever um arquivo já existente por padrão — precisa
    overwrite=true explícito. Rede de segurança contra apagar sem querer
    algo que já estava lá.
  - assistant.py deve tratar write_file como ação que exige confirmação
    (mesmo grupo do open_app/run_command) antes de executar de verdade.

Segue o padrão single-tool (SCHEMA / run()) usado pelos outros tools da
Verna, pra ser auto-descoberto pelo tools/registry.py.
"""

import json
import os

RAIZ_PADRAO = os.path.expanduser("~")
MAX_CONTEUDO_CHARS = 500_000  # trava de segurança, bem generosa

# Tools geradas pela Verna vivem aqui e SÓ podem ser criadas/editadas via
# create_tool. Escrever nesses arquivos com write_file pula a validação e o
# registro (a tool não carrega na sessão e perde o IMPLEMENTATION guardado).
PASTA_TOOLS_GERADAS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "generated")

SCHEMA = {
    "type": "function",
    "function": {
        "name": "write_file",
        "description": (
            "Creates or overwrites a file inside the user's home folder. Use "
            "'dados' (a real JSON object/array, not an escaped string) when "
            "writing a .json file — it's more reliable than building the JSON "
            "as a string argument. Use 'conteudo' for plain text or any other "
            "format. For JSON, pass 'reference_path' to preserve the key order of "
            "an existing JSON file; when overwriting an existing JSON, the destination "
            "is used as the reference automatically. Refuses to overwrite an existing "
            "file unless overwrite=true."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Full path of the file to create, e.g. 'C:\\\\Users\\\\Hir0\\\\Desktop\\\\material.json'.",
                },
                "dados": {
                    "description": (
                        "JSON content to write (object or array). Serialized with "
                        "indentation. Mutually exclusive with 'conteudo' — provide only one."
                    ),
                },
                "conteudo": {
                    "type": "string",
                    "description": (
                        "Plain text content to write as-is. Use for non-JSON files, "
                        "or when you already have the JSON as a formatted string."
                    ),
                },
                "reference_path": {
                    "type": "string",
                    "description": (
                        "Optional path to an existing JSON file whose key order should "
                        "be copied recursively into 'dados'. Keys not present in the "
                        "reference are appended after the known keys."
                    ),
                },
                "overwrite": {
                    "type": "boolean",
                    "description": "Set true to allow overwriting a file that already exists. Default false.",
                },
            },
            "required": ["path"],
            "anyOf": [{"required": ["dados"]}, {"required": ["conteudo"]}],
        },
    },
}


def _caminho_seguro(caminho):
    # Resolve links simbólicos em componentes existentes antes de verificar o
    # escopo. abspath/commonpath sozinhos permitem que um link dentro de HOME
    # aponte para fora dela.
    raiz = os.path.realpath(os.path.abspath(RAIZ_PADRAO))
    candidato = os.path.realpath(os.path.abspath(caminho))

    # No Windows, o sistema de arquivos é case-insensitive (ex: 'Hir0' e
    # 'hir0' são a mesma pasta), mas os.path.commonpath NÃO normaliza a
    # capitalização dos componentes do path (só a letra da unidade, tipo
    # 'C:'). Sem normcase aqui, um path escrito com capitalização diferente
    # da pasta real (ex: modelo escreve 'Hiro' em vez de 'Hir0') falha nessa
    # checagem mesmo apontando pra dentro da pasta correta — e falha em
    # silêncio, sem nenhuma pista de qual foi o path rejeitado.
    try:
        comum = os.path.commonpath([os.path.normcase(raiz), os.path.normcase(candidato)])
    except ValueError:
        return None  # ex: unidades de disco diferentes (C: vs D:)

    if comum != os.path.normcase(raiz):
        return None

    return candidato


def _dentro_de_tools_geradas(caminho):
    pasta = os.path.normcase(os.path.realpath(PASTA_TOOLS_GERADAS))
    alvo = os.path.normcase(os.path.realpath(caminho))
    try:
        return os.path.commonpath([pasta, alvo]) == pasta
    except ValueError:
        return False


def _reordenar_com_referencia(valor, referencia):
    """
    Reordena estruturas JSON recursivamente usando a ordem de `referencia`.

    - dict: chaves conhecidas seguem a ordem da referência; chaves extras
      permanecem depois, na ordem em que chegaram em `valor`.
    - list: cada item usa o item correspondente da referência. Se a referência
      tiver só um item, ele funciona como template para todos os itens.
    - escalares/tipos incompatíveis: mantém o valor original.
    """
    if isinstance(valor, dict) and isinstance(referencia, dict):
        resultado = {}

        for chave, ref_valor in referencia.items():
            if chave in valor:
                resultado[chave] = _reordenar_com_referencia(valor[chave], ref_valor)

        for chave, item in valor.items():
            if chave not in resultado:
                resultado[chave] = item

        return resultado

    if isinstance(valor, list) and isinstance(referencia, list) and referencia:
        resultado = []
        for indice, item in enumerate(valor):
            if indice < len(referencia):
                ref_item = referencia[indice]
            elif len(referencia) == 1:
                ref_item = referencia[0]
            else:
                resultado.append(item)
                continue
            resultado.append(_reordenar_com_referencia(item, ref_item))
        return resultado

    return valor


def _carregar_json_referencia(caminho):
    try:
        with open(caminho, "r", encoding="utf-8") as f:
            return json.load(f), None
    except OSError as e:
        return None, f"Erro lendo referência '{caminho}': {type(e).__name__}: {e}"
    except (json.JSONDecodeError, ValueError) as e:
        return None, f"Referência não é um JSON válido: {type(e).__name__}: {e}"


def run(args: dict) -> str:
    args = args or {}
    path = (args.get("path") or "").strip()
    dados = args.get("dados", None)
    conteudo = args.get("conteudo", None)
    overwrite = bool(args.get("overwrite", False))
    reference_path = (args.get("reference_path") or "").strip()

    if not path:
        return "Nenhum caminho de arquivo foi fornecido."

    if not os.path.isabs(path):
        return (
            f"Erro: '{path}' não é um caminho absoluto. Forneça o caminho completo "
            f"(ex: 'C:\\\\Users\\\\Hir0\\\\Desktop\\\\arquivo.txt'), não um nome relativo — "
            f"caminho relativo pode ser resolvido no diretório de trabalho errado."
        )

    if dados is None and conteudo is None:
        return "Nenhum conteúdo foi fornecido — use 'dados' (JSON) ou 'conteudo' (texto)."

    if dados is not None and conteudo is not None:
        return "Forneça 'dados' OU 'conteudo', não os dois ao mesmo tempo."

    if reference_path and dados is None:
        return "'reference_path' só pode ser usado junto com 'dados' (JSON)."

    caminho = _caminho_seguro(path)
    if caminho is None:
        candidato_tentado = os.path.abspath(path)
        return (
            f"Caminho inválido: '{candidato_tentado}' está fora do escopo permitido "
            f"de escrita (precisa estar dentro de '{os.path.abspath(RAIZ_PADRAO)}')."
        )

    if _dentro_de_tools_geradas(caminho):
        return (
            "Blocked: files in tools/generated are managed by create_tool and cannot be "
            "written with write_file. To make a new tool call create_tool(acao='criar', "
            "name=..., tool_description=..., implementation=<plain Python function body>). To fix "
            "or change an existing one call create_tool(acao='atualizar', name=..., "
            "implementation=...). Do not retry write_file for this file."
        )

    if os.path.exists(caminho) and not overwrite:
        return (
            f"'{caminho}' já existe. Passe overwrite=true se realmente quer "
            f"sobrescrever — por segurança, isso não é feito por padrão."
        )

    if dados is not None:
        referencia = None
        caminho_referencia = None

        if reference_path:
            caminho_referencia = _caminho_seguro(reference_path)
            if caminho_referencia is None:
                return (
                    "Caminho de referência inválido: fora do escopo permitido "
                    "(precisa estar dentro da pasta do usuário)."
                )
            if not os.path.isfile(caminho_referencia):
                return f"Arquivo de referência não encontrado: '{caminho_referencia}'."
        elif overwrite and os.path.isfile(caminho):
            # Ao editar um JSON existente, preserve automaticamente a ordem dele.
            caminho_referencia = caminho

        if caminho_referencia:
            referencia, erro = _carregar_json_referencia(caminho_referencia)
            if erro:
                return erro
            dados = _reordenar_com_referencia(dados, referencia)

        try:
            texto_final = json.dumps(dados, indent=2, ensure_ascii=False)
        except (TypeError, ValueError) as e:
            return f"Não foi possível serializar 'dados' como JSON: {type(e).__name__}: {e}"
    else:
        texto_final = str(conteudo)

    if len(texto_final) > MAX_CONTEUDO_CHARS:
        return f"Conteúdo grande demais ({len(texto_final)} caracteres, limite {MAX_CONTEUDO_CHARS})."

    try:
        pasta_destino = os.path.dirname(caminho)
        if pasta_destino:
            os.makedirs(pasta_destino, exist_ok=True)
        with open(caminho, "w", encoding="utf-8") as f:
            f.write(texto_final)
    except OSError as e:
        return f"Erro escrevendo '{caminho}': {type(e).__name__}: {e}"

    return f"Arquivo salvo em {caminho} ({len(texto_final)} caracteres)."


if __name__ == "__main__":
    print(run({
        "path": os.path.join(RAIZ_PADRAO, "teste_write_file.json"),
        "dados": {"exemplo": True, "valores": [1, 2, 3]},
        "overwrite": True,
    }))
