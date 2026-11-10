"""
Tool registry for Verna.

Every tool lives in its own file inside tools/ and exposes:
    SCHEMA : dict   -- Ollama/OpenAI-style function schema
    run(args: dict) -> str

This module auto-discovers built-in and generated tool files, builds the
TOOLS list to hand to Ollama, and routes calls to the right run().

Built-in tools live directly in tools/. User-approved generated tools live in
tools/generated/ and are always registered as confirmation-required.
"""

import importlib
import importlib.util
import os
import pkgutil
import traceback
import types

import tools
from tools.tool_result import dumps
from tools.execution_control import check, OperationStopped

TOOLS = []          # list of schemas sent to Ollama
_DISPATCH = {}       # name -> run() function
_TOOLS_REQUEREM_CONFIRMACAO = set()
RETIRED_TOOLS = {'read_file': 'read', 'list_files': 'list', 'file_search': 'glob'}


def _registrar(schema, run_fn, module_name, requer_confirmacao=False):
    try:
        name = schema["function"]["name"]
    except (KeyError, TypeError):
        print(f"[registry] tools/{module_name}.py has a malformed schema, skipping")
        return

    if name in _DISPATCH:
        print(f"[registry] duplicate tool name '{name}' in tools/{module_name}.py, skipping")
        return

    TOOLS.append(schema)
    _DISPATCH[name] = run_fn
    if requer_confirmacao:
        _TOOLS_REQUEREM_CONFIRMACAO.add(name)


def requer_confirmacao(name, args=None):
    """Whether a registered tool must ask the user before every execution."""
    args = args or {}
    if name == 'process_session':
        return args.get('action') in {'write', 'terminate', 'resize'}
    if name in {"execute_code", "run_tests", "desktop_open", "open_app", "run_command", "write_file", "download_file", "download_via_click", "create_tool"}:
        return True
    if name == "file_ops":
        return args.get("action") in {"write", "append", "edit", "move", "rename", "delete", "mkdir"}
    if name == "browser":
        return bool(args.get('dialog_accept')) or args.get("action") in {"click", "click_at", "type", "fill", "press", "hover", "select", "check", "evaluate"}
    if name == 'reminders':
        return args.get('acao') != 'listar'
    if name in {'routines', 'memory'}:
        return args.get('action') not in {'get', 'list', 'search'}
    if name in {'save_note', 'delete_note'}:
        return True
    if name == 'clipboard':
        return args.get('acao') != 'ler'
    return name in _TOOLS_REQUEREM_CONFIRMACAO


def _importar_tool_gerada(caminho: str):
    """Load a generated tool file and return (schema, run_fn). Compiles the
    source directly (no .pyc cache), so an edited file is never loaded stale."""
    pasta_geradas = os.path.realpath(os.path.join(os.path.dirname(__file__), "generated"))
    if os.path.realpath(os.path.dirname(caminho)) != pasta_geradas:
        raise ValueError("generated tools must live in tools/generated/")

    nome_modulo = "verna_generated_" + os.path.splitext(os.path.basename(caminho))[0]
    modulo = types.ModuleType(nome_modulo)
    modulo.__file__ = caminho
    with open(caminho, "r", encoding="utf-8") as arquivo:
        fonte = arquivo.read()
    exec(compile(fonte, caminho, "exec"), modulo.__dict__)

    schema = getattr(modulo, "SCHEMA", None)
    run_fn = getattr(modulo, "run", None)
    if not isinstance(schema, dict) or not callable(run_fn):
        raise ValueError("generated tool must define SCHEMA and callable run(args)")
    return schema, run_fn


def carregar_tool_gerada(caminho: str):
    """Import and register one persisted, user-approved generated tool."""
    schema, run_fn = _importar_tool_gerada(caminho)
    _registrar(schema, run_fn, os.path.basename(caminho), requer_confirmacao=True)


def recarregar_tool_gerada(caminho: str):
    """Re-import a generated tool and REPLACE its schema/run in the live
    registry (used by create_tool acao='atualizar'). TOOLS is modified in
    place, so every list that references it sees the new schema."""
    schema, run_fn = _importar_tool_gerada(caminho)
    nome = schema["function"]["name"]

    for i, existente in enumerate(TOOLS):
        if existente.get("function", {}).get("name") == nome:
            TOOLS[i] = schema
            break
    else:
        TOOLS.append(schema)

    _DISPATCH[nome] = run_fn
    _TOOLS_REQUEREM_CONFIRMACAO.add(nome)


def _discover():
    TOOLS.clear()
    _DISPATCH.clear()
    _TOOLS_REQUEREM_CONFIRMACAO.clear()

    for _, module_name, _ in pkgutil.iter_modules(tools.__path__):
        if module_name in ("registry",):
            continue

        try:
            module = importlib.import_module(f"tools.{module_name}")
        except Exception:
            print(f"[registry] failed to load tools/{module_name}.py:")
            traceback.print_exc()
            continue

        # Pattern A: single tool per file -> SCHEMA + run()
        schema = getattr(module, "SCHEMA", None)
        run_fn = getattr(module, "run", None)

        if schema is not None and run_fn is not None:
            _registrar(schema, run_fn, module_name)
            continue

        # Pattern B: multiple tools per file -> SCHEMAS (list) + DISPATCH (dict)
        schemas = getattr(module, "SCHEMAS", None)
        dispatch_map = getattr(module, "DISPATCH", None)

        if schemas is not None and dispatch_map is not None:
            for s in schemas:
                try:
                    name = s["function"]["name"]
                except (KeyError, TypeError):
                    print(f"[registry] tools/{module_name}.py has a malformed schema in SCHEMAS, skipping it")
                    continue

                fn = dispatch_map.get(name)
                if fn is None:
                    print(f"[registry] tools/{module_name}.py: no DISPATCH entry for '{name}', skipping it")
                    continue

                _registrar(s, fn, module_name)
            continue

        # Not a tool file (e.g. a shared helper module) — skip silently.

    pasta_geradas = os.path.join(os.path.dirname(__file__), "generated")
    if os.path.isdir(pasta_geradas):
        for nome_arquivo in sorted(os.listdir(pasta_geradas)):
            if not nome_arquivo.endswith(".py") or nome_arquivo.startswith("_"):
                continue
            caminho = os.path.join(pasta_geradas, nome_arquivo)
            try:
                carregar_tool_gerada(caminho)
            except Exception:
                print(f"[registry] failed to load generated tool {nome_arquivo}:")
                traceback.print_exc()


def argument_error(name, args):
    """Describe missing top-level fields without executing or guessing values."""
    if not isinstance(args, dict):
        return dumps(f"Error: {name} arguments must be an object.", 'error')
    definition = next((item['function'] for item in TOOLS
                       if item['function']['name'] == name), {})
    parameters = definition.get('parameters', {})
    missing = [key for key in parameters.get('required', []) if key not in args]
    if missing:
        details = {key: parameters.get('properties', {}).get(key, {}) for key in missing}
        return dumps({'error': f"Missing required arguments for {name}: {', '.join(missing)}",
                      'required_parameters': details,
                      'next_step': 'Correct the arguments using the loaded tool schema; do not repeat the same call.'}, 'error')
    try:
        from tools.tool_protocol import validate_arguments
        validate_arguments(args, parameters)
    except ValueError as exc:
        guidance = {}
        if name == 'file_ops' and args.get('action') == 'grep':
            guidance = {'required_parameters': {key: parameters.get('properties', {}).get(key, {})
                                               for key in ('action', 'path', 'regex')},
                        'example': {'action': 'grep', 'path': '.', 'regex': 'search text', 'literal': True},
                        'note': 'regex is the STRING content query; pattern is a file-name glob; find is only for edit.'}
        if name == 'file_ops' and 'expected_sha256' in args:
            guidance['hash_recovery'] = ('expected_sha256 is optional and must be the exact full 64-character value. '
                'Reread and use the short expected_revision token, or omit optional preconditions for an ordinary '
                'guarded conversation edit. Never guess or repair a hash.')
        return dumps({'error': f'Invalid arguments for {name}: {exc}', **guidance,
                      'next_step': 'Correct the arguments using the supplied schema; no call was executed.'}, 'error')
    return None


def dispatch(name: str, args: dict) -> str:
    """Run a tool by name and always return a string (never raise)."""
    fn = _DISPATCH.get(name)
    if fn is None:
        if name in RETIRED_TOOLS:
            return dumps({'error': f"Tool '{name}' was removed; use file_ops.",
                          'replacement': {'name': 'file_ops', 'action': RETIRED_TOOLS[name]},
                          'next_step': 'Load the file_ops schema and supply its required arguments. No action was executed.'}, 'error')
        return dumps(f"Error: unknown tool '{name}'", 'error')

    try:
        check()
        invalid = argument_error(name, args)
        if invalid:
            return invalid
        from tools import capabilities
        capabilities.check(name, args or {})
        return dumps(fn(args or {}))
    except PermissionError as exc:
        return dumps(str(exc), 'blocked')
    except OperationStopped as exc:
        return dumps(str(exc), exc.status)
    except Exception as e:
        return dumps(f"Error running tool '{name}': {type(e).__name__}: {e}", 'error')


# Discover tools on import.
_discover()
