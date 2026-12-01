"""
Tool registry for Verna.

Every tool lives in its own file inside tools/ and exposes:
    SCHEMA : dict   -- OpenAI-compatible function schema
    run(args: dict) -> str

This module auto-discovers built-in and generated tool files, builds the
TOOLS list to hand to the runtime, and routes calls to the right run().

Built-in tools live directly in tools/. User-approved generated tools live in
tools/generated/ and are always registered as confirmation-required.
"""

import importlib
import importlib.util
import hashlib
import os
import pkgutil
import traceback
import types
import threading

import tools
from tools.tool_result import dumps
from tools.execution_control import check, OperationStopped

TOOLS = []          # list of schemas sent to the runtime
_DISPATCH = {}       # name -> run() function
_TOOLS_REQUEREM_CONFIRMACAO = set()
GENERATED_DIR = os.path.join(os.path.dirname(__file__), 'generated')
_GENERATED_SOURCES = {}  # absolute path -> (source digest, registered name)
_GENERATED_LOCK = threading.RLock()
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


APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Disposable output folders inside the application tree; everything else there
# is code, configuration or instructions that control the agent itself.
_APP_SCRATCH_DIRS = ('output', 'results', 'screenshots')
_FILE_OPS_MUTATIONS = {'write', 'append', 'edit', 'mkdir', 'move', 'rename'}


def _real(path, base=None):
    path = os.path.expanduser(str(path))
    if not os.path.isabs(path):
        path = os.path.join(base or os.getcwd(), path)
    return os.path.normcase(os.path.realpath(path))


def _inside(path, root):
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:
        return False  # Different drives.


def _file_write_needs_confirmation(path, workspace=None):
    """Writes need approval unless they target the active project folder.

    The application's own source always asks, even when it is the active
    project, so a prompt-injected model cannot silently edit its own
    permission checks or instructions.
    """
    target = _real(path, workspace)
    app_root = _real(APP_ROOT)
    if _inside(target, app_root):
        return not any(_inside(target, os.path.join(app_root, folder)) for folder in _APP_SCRATCH_DIRS)
    return not (workspace and _inside(target, _real(workspace)))


def requer_confirmacao(name, args=None, workspace=None):
    """Whether a registered tool must ask the user before this execution.

    This is the single confirmation gate. ``workspace`` is the active project
    folder, used to let routine file edits inside it run without a dialog.
    """
    args = args or {}
    from tools.sensitive import sensitive_read
    if sensitive_read(name, args, workspace):
        return True
    if name == 'mcp':
        return args.get('action') in {'list_tools', 'call_tool'}
    if name == 'desktop':
        return args.get('action') not in {'screenshot', 'observe', 'windows', 'elements'}
    if name == 'process_session':
        return args.get('action') in {'write', 'terminate', 'resize'}
    # run_tests executes whatever test code exists, including tests the model just wrote.
    if name in {"execute_code", "desktop_open", "open_app", "run_command", "run_tests", "write_file",
                "download_file", "download_via_click"}:
        return True
    if name == "file_ops":
        action = args.get("action")
        if action == 'delete':
            return True
        if action not in _FILE_OPS_MUTATIONS:
            return False
        paths = [args.get('path')] + ([args.get('destination')] if action in {'move', 'rename'} else [])
        # Missing/invalid paths fail in the tool itself; ask rather than guess.
        return any(not isinstance(p, str) or not p.strip() or _file_write_needs_confirmation(p, workspace)
                   for p in paths)
    if name == 'reminders':
        return args.get('acao') != 'listar'
    if name in {'routines', 'memory'}:
        return args.get('action') not in {'get', 'list', 'search'}
    return name in _TOOLS_REQUEREM_CONFIRMACAO


def _importar_tool_gerada(caminho: str):
    """Load a generated tool and return (schema, run_fn, source_digest). Compiles the
    source directly (no .pyc cache), so an edited file is never loaded stale."""
    pasta_geradas = os.path.realpath(GENERATED_DIR)
    if os.path.realpath(os.path.dirname(caminho)) != pasta_geradas:
        raise ValueError("generated tools must live in tools/generated/")

    nome_modulo = "verna_generated_" + os.path.splitext(os.path.basename(caminho))[0]
    modulo = types.ModuleType(nome_modulo)
    modulo.__file__ = caminho
    with open(caminho, 'rb') as arquivo:
        raw = arquivo.read()
    fonte = raw.decode('utf-8')
    exec(compile(fonte, caminho, "exec"), modulo.__dict__)

    schema = getattr(modulo, "SCHEMA", None)
    run_fn = getattr(modulo, "run", None)
    if not isinstance(schema, dict) or not callable(run_fn):
        raise ValueError("generated tool must define SCHEMA and callable run(args)")
    return schema, run_fn, hashlib.sha256(raw).hexdigest()


def carregar_tool_gerada(caminho: str):
    """Import and register one persisted, user-approved generated tool."""
    schema, run_fn, digest = _importar_tool_gerada(caminho)
    name = schema['function']['name']
    if name in _DISPATCH:
        raise ValueError(f"tool name '{name}' conflicts with an existing tool")
    _registrar(schema, run_fn, os.path.basename(caminho), requer_confirmacao=True)
    _GENERATED_SOURCES[os.path.abspath(caminho)] = (digest, name)


def recarregar_tool_gerada(caminho: str):
    """Re-import a generated tool and REPLACE its schema/run in the live
    registry (used by the create-tool skill). TOOLS is modified in
    place, so every list that references it sees the new schema."""
    schema, run_fn, digest = _importar_tool_gerada(caminho)
    nome = schema["function"]["name"]
    previous = _GENERATED_SOURCES.get(os.path.abspath(caminho))
    if previous is None or previous[1] != nome:
        raise ValueError('Updates must preserve the registered generated tool name.')

    for i, existente in enumerate(TOOLS):
        if existente.get("function", {}).get("name") == nome:
            TOOLS[i] = schema
            break
    else:
        TOOLS.append(schema)

    _DISPATCH[nome] = run_fn
    _TOOLS_REQUEREM_CONFIRMACAO.add(nome)
    _GENERATED_SOURCES[os.path.abspath(caminho)] = (digest, nome)


_FAILED_GENERATED = {}  # path -> digest of a version that failed to load


def refresh_generated_tools():
    """Pick up skill-script changes in this process without restarting Verna."""
    changes = {'loaded': [], 'removed': [], 'errors': []}
    with _GENERATED_LOCK:
        paths = {os.path.abspath(os.path.join(GENERATED_DIR, name))
                 for name in os.listdir(GENERATED_DIR)
                 if name.endswith('.py') and not name.startswith('_')} if os.path.isdir(GENERATED_DIR) else set()
        for path in sorted(set(_GENERATED_SOURCES) - paths):
            _, name = _GENERATED_SOURCES.pop(path)
            TOOLS[:] = [s for s in TOOLS if s['function']['name'] != name]
            _DISPATCH.pop(name, None)
            _TOOLS_REQUEREM_CONFIRMACAO.discard(name)
            changes['removed'].append(name)
        for path in set(_FAILED_GENERATED) - paths:
            _FAILED_GENERATED.pop(path, None)
        for path in sorted(paths):
            digest = None
            try:
                with open(path, 'rb') as source:
                    digest = hashlib.sha256(source.read()).hexdigest()
                previous = _GENERATED_SOURCES.get(path)
                if previous and previous[0] == digest:
                    continue
                if _FAILED_GENERATED.get(path) == digest:
                    # Already reported; re-executing a broken module's top level
                    # after every command only repeats its side effects and error.
                    continue
                if previous:
                    recarregar_tool_gerada(path)
                else:
                    carregar_tool_gerada(path)
                _FAILED_GENERATED.pop(path, None)
                changes['loaded'].append(_GENERATED_SOURCES[path][1])
            except Exception as exc:
                if digest is not None:
                    _FAILED_GENERATED[path] = digest
                changes['errors'].append({'path': path, 'error': str(exc)})
    return changes


def _discover():
    TOOLS.clear()
    _DISPATCH.clear()
    _TOOLS_REQUEREM_CONFIRMACAO.clear()
    _GENERATED_SOURCES.clear()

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

    pasta_geradas = GENERATED_DIR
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
        if name == 'create_tool':
            return dumps({'error': 'Tool create_tool was replaced by the create-tool skill.',
                          'next_step': "Read skills(action='read', name='create-tool') and follow its workflow."}, 'error')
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
