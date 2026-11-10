"""Create or update a persistent Python tool for Verna after explicit user approval.

Two actions:
  - acao="criar":     creates a new generated tool (tools/generated/<name>.py)
  - acao="atualizar": rewrites an EXISTING generated tool in place and reloads it
                      in the current session. Fields not provided (description,
                      parameters, imports, implementation) are kept as they were.

Only tools in tools/generated/ can be updated. Built-in tools are never touched.
Both actions go through CONFIRM_REQUIRED in verna_core.py, so the user approves
every create/update (the confirmation modal shows the code that will be saved).
"""

import ast
import json
import os
import re
import tempfile
import textwrap
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError


SCHEMA = {
    "type": "function",
    "function": {
        "name": "create_tool",
        "description": (
            "Create a new reusable Python tool, or UPDATE an existing generated "
            "tool. Use acao='criar' for a new tool. Use acao='atualizar' to fix "
            "or change a tool that was previously created with create_tool "
            "(e.g. it returned nothing, raised an error, or needs new behavior): "
            "send only the fields that change; the rest is kept. ALWAYS use "
            "create_tool(acao='atualizar') to edit a generated tool — never "
            "edit its file with write_file. For native tools and shared helpers "
            "in the tools directory use file_ops to inspect/edit their source; "
            "this tool manages only tools/generated. Native edits require restarting Verna. "
            "Provide a snake_case name, the Python body of run(args) as "
            "'implementation' (put any imports at the top; it MUST return a "
            "string), and a JSON Schema object in "
            "'parameters' (use {} or omit it for tools without arguments). "
            "Always send acao explicitly. For criar, send name, tool_description "
            "and the COMPLETE non-empty implementation in the SAME call. A schema "
            "alone does not create a working tool. Only atualizar may "
            "omit implementation to keep the existing code. "
            "For a small repair, atualizar accepts function_name plus function_source "
            "(one complete def with that name), preserving all other functions. "
            "The user must approve every create/update and every execution."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "acao": {
                    "type": "string",
                    "enum": ["criar", "atualizar"],
                    "description": "REQUIRED: 'criar' for a new tool, 'atualizar' to modify an existing generated tool. If the name already exists, use 'atualizar'.",
                },
                "name": {"type": "string", "description": "snake_case tool name (must already exist when acao='atualizar')."},
                "tool_description": {"type": "string", "description": "What the tool does and when to use it. Required for 'criar'. This name avoids reserved schema keys in the Gemma renderer."},
                "parameters": {
                    "type": "object",
                    "description": (
                        "JSON Schema of run(args): {\"type\": \"object\", \"properties\": {...}, "
                        "\"required\": [...]}. Optional for tools with no arguments."
                    ),
                },
                "implementation": {
                    "type": "string",
                    "minLength": 1,
                    "description": (
                        "Complete Python function BODY for run(args: dict) -> str (no 'def' line). "
                        "Put real import statements at its top, including third-party packages when "
                        "needed. Read arguments from 'args' and return a string. No TODO, ellipsis "
                        "(...), XML tags, or placeholder code. Required for 'criar'."
                    ),
                },
                "function_name": {"type": "string", "description": "For atualizar only: name of one existing top-level function to replace."},
                "function_source": {"type": "string", "description": "For atualizar only: complete Python def matching function_name. Use instead of implementation for a small repair."},
            },
            "required": ["acao", "name"],
            "anyOf": [
                {
                    "properties": {"acao": {"enum": ["atualizar"]}},
                    "required": ["acao"],
                },
                {"required": ["tool_description", "implementation"]},
            ],
        },
    },
}

PASTA_GERADAS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "generated")
_MARCACAO_DE_TOOL_CALL = re.compile(r"</?(?:parameter|tool_call|tools)(?:\s|=|>)", re.IGNORECASE)
_COMENTARIO_PENDENTE = re.compile(r"^\s*#.*\b(?:TODO|FIXME)\b", re.IGNORECASE | re.MULTILINE)


# -- validation / code generation -------------------------------------------

_RE_LINHA_CERCA = re.compile(r"^\s*`{1,3}\s*(python|py)?\s*`{0,3}\s*$", re.IGNORECASE)


def _sem_cercas(texto):
    """Removes markdown noise the model wraps around code: fence lines
    (```python, ``python`, ```) and single backticks around each line
    (`def run(args):`). Python never starts a line with a backtick, so this
    cannot damage real code."""
    linhas = []
    for linha in texto.splitlines():
        if _RE_LINHA_CERCA.match(linha):
            continue
        bruta = linha.rstrip()
        sem_indent = bruta.lstrip()
        if sem_indent.startswith("`"):
            indent = bruta[: len(bruta) - len(sem_indent)]
            miolo = sem_indent.lstrip("`").rstrip("`")
            linha = indent + miolo
        linhas.append(linha)
    return "\n".join(linhas).strip()


def _desescapar(texto):
    """Models sometimes send line breaks as the two characters backslash + n."""
    return texto.replace("\\n", "\n").replace("\\t", "\t").replace('\\"', '"')


def _parsear(campo: str, texto: object) -> tuple[str, ast.Module]:
    """Parses a code field leniently. Returns (clean_text, ast.Module).
    Tries the text as sent, then with escaped line breaks decoded; strips
    markdown fences in both. Raises ValueError naming the field and the
    offending line, so the model (and the user) can see what is wrong."""
    if texto is None:
        texto = ""
    if not isinstance(texto, str):
        raise ValueError(f"'{campo}' must be a string of Python code")

    candidatos = [texto]
    if any(marca in texto for marca in ("\\n", "\\t", '\\"')):
        candidatos.append(_desescapar(texto))

    erros: list[tuple[SyntaxError, str]] = []
    for candidato in candidatos:
        limpo = textwrap.dedent(_sem_cercas(candidato)).strip()
        try:
            return limpo, ast.parse(limpo)
        except SyntaxError as erro:
            erros.append((erro, limpo))

    # If escaped line breaks were decoded, report the error in that candidate:
    # it points at the remaining invalid Python instead of the literal '\\n'.
    erro_original, texto_original = erros[-1]
    linhas = texto_original.splitlines()
    numero = int(erro_original.lineno or 1)
    linha = linhas[numero - 1] if 0 < numero <= len(linhas) else ""
    raise ValueError(
        f"'{campo}' is not valid Python ({erro_original.msg}) at line {numero}: {linha[:100]!r}. "
        "Send complete Python source with actual imports and statements. "
        "Remove TODOs, ellipsis placeholders, XML tags (such as </parameter>), "
        "markdown fences and explanations."
    )


def _preparar_codigo(imports, implementacao):
    """Returns (imports_text, implementation_text) cleaned and validated.
    If 'imports' contains code that is not an import, that code is moved to the
    front of the implementation instead of being rejected."""
    imports_txt, imports_arvore = _parsear("imports", imports)
    implementacao_txt, _ = _parsear("implementation", implementacao)

    so_imports = [n for n in imports_arvore.body if isinstance(n, (ast.Import, ast.ImportFrom))]
    outros = [n for n in imports_arvore.body if not isinstance(n, (ast.Import, ast.ImportFrom))]

    if outros:
        extra = "\n".join(ast.unparse(n) for n in outros)
        implementacao_txt = (extra + "\n" + implementacao_txt).strip()
        _parsear("implementation", implementacao_txt)
    imports_txt = "\n".join(ast.unparse(n) for n in so_imports)

    return imports_txt, implementacao_txt


def _normalizar_parametros(parametros):
    if parametros is None or parametros == "":
        parametros = {}
    if isinstance(parametros, str):
        try:
            parametros = json.loads(parametros)
        except ValueError:
            raise ValueError("parameters must be a JSON Schema object, not free text")
    if not isinstance(parametros, dict):
        raise ValueError("parameters must be a JSON Schema object")
    parametros = dict(parametros)
    parametros.setdefault("type", "object")
    parametros.setdefault("properties", {})
    parametros.setdefault("required", [])
    if isinstance(parametros["properties"], dict):
        # {"city": "string"} -> {"city": {"type": "string"}}
        parametros["properties"] = {
            chave: ({"type": valor} if isinstance(valor, str) else valor)
            for chave, valor in parametros["properties"].items()
        }
    return parametros


def _garante_saida(bloco):
    """Conservative check that a block cannot fall through without returning."""
    for no in bloco:
        if isinstance(no, (ast.Return, ast.Raise)):
            return True
        if isinstance(no, ast.If) and no.orelse:
            if _garante_saida(no.body) and _garante_saida(no.orelse):
                return True
        if isinstance(no, (ast.Try, ast.TryStar)):
            if _garante_saida(no.finalbody):
                return True
            if _garante_saida(no.body) and all(_garante_saida(h.body) for h in no.handlers):
                if not no.orelse or _garante_saida(no.orelse):
                    return True
        if isinstance(no, (ast.With, ast.AsyncWith)) and _garante_saida(no.body):
            return True
    return False


def _validar_ferramenta_gerada(descricao, parametros, imports, implementacao, codigo_funcao):
    campos = (descricao, imports, implementacao, json.dumps(parametros, ensure_ascii=False))
    if any(_MARCACAO_DE_TOOL_CALL.search(campo) for campo in campos):
        raise ValueError("tool-call XML tags leaked into the tool source/schema; send clean fields")
    if _COMENTARIO_PENDENTE.search(implementacao):
        raise ValueError("implementation contains a TODO/FIXME comment; send finished code")
    arvore = ast.parse(codigo_funcao)
    funcao = next((no for no in arvore.body if isinstance(no, ast.FunctionDef) and no.name == "_run"), None)
    if funcao is None:
        raise ValueError("implementation must define run(args) or provide its Python body")
    if any(isinstance(no, ast.Constant) and no.value is Ellipsis for no in ast.walk(funcao)):
        raise ValueError("implementation contains an ellipsis placeholder (...); send finished code")
    if not _garante_saida(funcao.body):
        raise ValueError("run(args) can finish without returning a result; cover every action/path")

    declaradas = set(parametros["properties"])
    if parametros.get("additionalProperties") is True:
        return
    usadas = set()
    for no in ast.walk(funcao):
        if isinstance(no, ast.Call) and isinstance(no.func, ast.Attribute):
            if isinstance(no.func.value, ast.Name) and no.func.value.id == "args":
                if no.func.attr == "get" and no.args and isinstance(no.args[0], ast.Constant):
                    if isinstance(no.args[0].value, str):
                        usadas.add(no.args[0].value)
        if isinstance(no, ast.Subscript) and isinstance(no.value, ast.Name) and no.value.id == "args":
            if isinstance(no.slice, ast.Constant) and isinstance(no.slice.value, str):
                usadas.add(no.slice.value)
    faltando = usadas - declaradas
    if faltando:
        raise ValueError(
            "parameters.properties must declare every argument read from args: "
            + ", ".join(sorted(faltando))
        )


def _montar_modulo(nome, descricao, parametros, imports, implementacao):
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,47}", nome or ""):
        raise ValueError("name must be 2-48 lowercase letters, digits, or underscores and start with a letter")
    if not isinstance(descricao, str) or not descricao.strip():
        raise ValueError("description cannot be empty")

    parametros = _normalizar_parametros(parametros)
    try:
        Draft202012Validator.check_schema(parametros)
    except SchemaError as exc:
        raise ValueError('parameters is not valid JSON Schema: ' + exc.message) from exc
    if parametros.get("type") != "object":
        raise ValueError("parameters must be a JSON Schema object with type='object'")
    propriedades = parametros["properties"]
    if not isinstance(propriedades, dict):
        raise ValueError("parameters.properties must be an object")
    if any(not isinstance(chave, str) or not isinstance(valor, dict)
           for chave, valor in propriedades.items()):
        raise ValueError("each parameter property must have a name and a JSON Schema object")
    obrigatorios = parametros["required"]
    if not isinstance(obrigatorios, list) or any(not isinstance(item, str) for item in obrigatorios):
        raise ValueError("parameters.required must be a list")
    if not set(obrigatorios).issubset(propriedades):
        raise ValueError("parameters.required can only name declared properties")

    if len(str(implementacao or "")) > 60_000 or len(str(imports or "")) > 10_000:
        raise ValueError("generated code exceeds the size limit")

    imports, implementacao = _preparar_codigo(imports, implementacao)
    if not implementacao or not ast.parse(implementacao).body:
        raise ValueError(
            "missing executable code in 'implementation'. Nothing was created. "
            "Retry create_tool with the complete Python body of run(args) in "
            "'implementation', including a return statement, together with name, "
            "description and the other tool fields. Imports and a parameter schema "
            "are not an implementation. Do not edit create_tool to bypass this check."
        )

    arvore_impl = ast.parse(implementacao)
    # Generated metadata and _run belong to this module builder. Pasting a
    # saved tool wholesale would overwrite new metadata and rename its public
    # wrapper into a second _run that recursively calls itself.
    reserved = {'SCHEMA', 'IMPORTS', 'IMPLEMENTATION', '_run'}
    for node in arvore_impl.body:
        names = []
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names = [node.name]
        elif isinstance(node, ast.Assign):
            names = [name.id for target in node.targets for name in ast.walk(target)
                     if isinstance(name, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names = [node.target.id]
        if reserved.intersection(names):
            raise ValueError('implementation includes generated metadata or _run. Send only helper '
                             'code and def run(args), without SCHEMA, IMPORTS, IMPLEMENTATION or the generated wrapper.')
    if sum(isinstance(node, ast.FunctionDef) and node.name == 'run' for node in arvore_impl.body) > 1:
        raise ValueError('implementation must contain at most one def run(args)')
    definiu_run = any(
        isinstance(no, ast.FunctionDef) and no.name == "run" for no in arvore_impl.body
    )

    if definiu_run:
        # The model sent a whole "def run(args): ..." instead of just the body.
        # Nesting it inside _run would define it and never call it (the tool
        # would return nothing), so use it as the function itself.
        permitidos = (
            ast.Import, ast.ImportFrom, ast.FunctionDef, ast.ClassDef,
            ast.Assign, ast.AnnAssign,
        )
        for no in arvore_impl.body:
            e_docstring = (
                isinstance(no, ast.Expr)
                and isinstance(no.value, ast.Constant)
                and isinstance(no.value.value, str)
            )
            if not isinstance(no, permitidos) and not e_docstring:
                raise ValueError(
                    "when implementation defines 'def run(args)', everything else at its top level "
                    "must be imports, helper functions, classes or constants"
                )
        for no in arvore_impl.body:
            if isinstance(no, ast.FunctionDef) and no.name == "run":
                no.name = "_run"
        ast.fix_missing_locations(arvore_impl)
        codigo_funcao = ((imports + "\n\n") if imports else "") + ast.unparse(arvore_impl) + "\n"
    else:
        corpo = textwrap.indent(implementacao, "    ")
        imports_funcao = textwrap.indent(imports, "    ") if imports else ""
        corpo_com_imports = "\n".join(parte for parte in (imports_funcao, corpo) if parte)
        codigo_funcao = f"def _run(args):\n{corpo_com_imports}\n"
    compile(codigo_funcao, f"<{nome}:run>", "exec")
    _validar_ferramenta_gerada(descricao, parametros, imports, implementacao, codigo_funcao)

    schema = {
        "type": "function",
        "function": {
            "name": nome,
            "description": descricao.strip(),
            "parameters": parametros,
        },
    }

    # SCHEMA / IMPORTS / IMPLEMENTATION are plain literals so a later
    # acao='atualizar' can read them back (ast.literal_eval) and keep whatever
    # the update does not change. run() wraps _run() so a body that forgets to
    # return gives a clear error instead of the string "None".
    codigo = "\n".join([
        f"SCHEMA = {schema!r}",
        f"IMPORTS = {imports!r}",
        f"IMPLEMENTATION = {implementacao!r}",
        "",
        "",
        codigo_funcao,
        "",
        "def run(args: dict) -> str:",
        "    resultado = _run(args or {})",
        "    if resultado is None:",
        "        return \"Error: this tool's implementation returned nothing. It must return a string.\"",
        "    return resultado if isinstance(resultado, str) else str(resultado)",
        "",
    ])
    compile(codigo, f"<{nome}>", "exec")
    return codigo


def _ler_existente(caminho):
    """Reads SCHEMA / IMPORTS / IMPLEMENTATION literals from a generated tool
    file WITHOUT executing it. Files made by older versions have only SCHEMA."""
    try:
        with open(caminho, "r", encoding="utf-8") as arquivo:
            arvore = ast.parse(arquivo.read())
    except (OSError, SyntaxError):
        return {}

    dados = {}
    for no in arvore.body:
        if (
            isinstance(no, ast.Assign)
            and len(no.targets) == 1
            and isinstance(no.targets[0], ast.Name)
            and no.targets[0].id in ("SCHEMA", "IMPORTS", "IMPLEMENTATION")
        ):
            try:
                dados[no.targets[0].id] = ast.literal_eval(no.value)
            except (ValueError, SyntaxError):
                pass
    return dados


def _gravar_atomico(caminho, codigo):
    pasta = os.path.dirname(caminho)
    temporario = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", suffix=".tmp", dir=pasta, delete=False
        ) as arquivo:
            temporario = arquivo.name
            arquivo.write(codigo)
        os.replace(temporario, caminho)
        temporario = None
    finally:
        if temporario and os.path.exists(temporario):
            os.remove(temporario)


# -- actions ------------------------------------------------------------------

def _criar(nome, args):
    from tools import registry

    if any(t.get("function", {}).get("name") == nome for t in registry.TOOLS):
        return (
            f"Error: a tool named '{nome}' already exists. To change a generated "
            f"tool, call create_tool with acao='atualizar'; otherwise choose another name."
        )

    try:
        codigo = _montar_modulo(
            nome=nome,
            descricao=args.get("description"),
            parametros=args.get("parameters"),
            imports=args.get("imports") or "",
            implementacao=args.get("implementation"),
        )
    except (SyntaxError, TypeError, ValueError) as erro:
        return f"Error: invalid generated tool: {type(erro).__name__}: {erro}"

    caminho = os.path.join(PASTA_GERADAS, nome + ".py")
    os.makedirs(PASTA_GERADAS, exist_ok=True)
    if os.path.exists(caminho):
        return (
            f"Error: a generated tool file already exists at {caminho} but is not loaded. "
            "It was not changed. Use acao='atualizar' to rewrite it."
        )

    try:
        _gravar_atomico(caminho, codigo)
        registry.carregar_tool_gerada(caminho)
        if not any(t.get("function", {}).get("name") == nome for t in registry.TOOLS):
            raise ValueError(f"tool name '{nome}' conflicts with an existing tool")
    except Exception as erro:
        if os.path.exists(caminho):
            os.remove(caminho)
        return f"Error: could not register generated tool: {type(erro).__name__}: {erro}"

    return (
        f"Tool '{nome}' created and registered for this session at {caminho}. "
        "Its source passed static checks; its external behavior is not yet verified. "
        "It will also load on future starts. User confirmation is required each time it is executed."
    )


def _atualizar(nome, args):
    from tools import registry

    caminho = os.path.join(PASTA_GERADAS, nome + ".py") if re.fullmatch(r"[a-z][a-z0-9_]{1,47}", nome or "") else ""
    if not caminho or not os.path.isfile(caminho):
        if any(t.get("function", {}).get("name") == nome for t in registry.TOOLS):
            return f"Error: '{nome}' is a built-in tool and cannot be modified with create_tool."
        return f"Error: there is no generated tool named '{nome}'. Use acao='criar' to create it."

    existente = _ler_existente(caminho)
    funcao_antiga = (existente.get("SCHEMA") or {}).get("function", {})

    descricao = args.get("description") or funcao_antiga.get("description")
    parametros = args.get("parameters") if args.get("parameters") is not None else funcao_antiga.get("parameters")
    imports = args.get("imports") if args.get("imports") is not None else (existente.get("IMPORTS") or "")
    implementacao = args.get("implementation") or existente.get("IMPLEMENTATION")

    if not implementacao:
        return (
            f"Error: the saved source of '{nome}' has no stored implementation (it was made by an "
            "older version), so send the full 'implementation' (and 'imports' if needed). "
            f"Use file_ops(action=read) on {caminho} to see the current code."
        )

    try:
        if 'function_name' in args or 'function_source' in args:
            if 'implementation' in args:
                raise ValueError('send function_name/function_source OR implementation, not both')
            function_name = args.get('function_name')
            _, replacement = _parsear('function_source', args.get('function_source'))
            if (not isinstance(function_name, str) or not function_name.isidentifier()
                    or function_name in {'_run'} or len(replacement.body) != 1
                    or not isinstance(replacement.body[0], ast.FunctionDef)
                    or replacement.body[0].name != function_name):
                raise ValueError('function_source must define exactly one function matching function_name')
            _, previous = _parsear('saved implementation', implementacao)
            matches = [i for i, node in enumerate(previous.body)
                       if isinstance(node, ast.FunctionDef) and node.name == function_name]
            if len(matches) != 1:
                raise ValueError('function_name must match exactly one existing top-level function')
            previous.body[matches[0]] = replacement.body[0]
            implementacao = ast.unparse(previous)
        codigo = _montar_modulo(nome, descricao, parametros, imports, implementacao)
    except (SyntaxError, TypeError, ValueError) as erro:
        return f"Error: invalid updated tool (nothing was changed): {type(erro).__name__}: {erro}"

    try:
        with open(caminho, "r", encoding="utf-8") as arquivo:
            fonte_antiga = arquivo.read()
    except OSError as erro:
        return f"Error: could not read the current tool file: {type(erro).__name__}: {erro}"

    try:
        _gravar_atomico(caminho, codigo)
        registry.recarregar_tool_gerada(caminho)
    except Exception as erro:
        # roll back so a bad update never leaves a broken tool on disk
        try:
            _gravar_atomico(caminho, fonte_antiga)
            registry.recarregar_tool_gerada(caminho)
        except Exception:
            pass
        return (
            f"Error: could not apply the update, the previous version was restored: "
            f"{type(erro).__name__}: {erro}"
        )

    return (
        f"Tool '{nome}' updated and reloaded for this session ({caminho}). "
        "Its source passed static checks; its external behavior is not yet verified. "
        "User confirmation is still required each time it is executed."
    )


def run(args: dict) -> str:
    args = dict(args or {})
    if "tool_description" in args:
        # Keep persisted metadata and older direct callers compatible. Never
        # silently select one of two conflicting descriptions.
        if "description" in args and args["description"] != args["tool_description"]:
            return "Error: conflicting description and tool_description; nothing was changed."
        args["description"] = args.pop("tool_description")
    acao = str(args.get("acao") or "").strip().lower()
    nome = str(args.get("name") or "").strip()

    if not acao:
        return (
            "Error: required field 'acao' is missing. Send acao='criar' for a new tool "
            "or acao='atualizar' to change an existing generated tool. "
            "Nothing was created or updated."
        )

    if acao == "criar":
        if 'function_name' in args or 'function_source' in args:
            return 'Error: function patches require acao=atualizar on an existing generated tool.'
        return _criar(nome, args)
    if acao == "atualizar":
        return _atualizar(nome, args)
    return "Error: acao must be 'criar' or 'atualizar'."
