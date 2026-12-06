"""`verna --setup`: point Verna at llama-server and GGUF models from a terminal.

The desktop app does this in Configurações → Modelo e inferência; on Linux there is no
desktop app, so this is the way in. Changes are validated and saved together
(``factory.update_settings``) without starting the server: the next message starts it.
"""
import argparse
import os
import sys

DESCRIPTION = """Choose the llama.cpp server and models Verna runs on, then check the result.

With no options it shows the current setup. Paths are checked, hashed and saved together;
nothing is saved if any of them is wrong. The server starts with the next message."""

EXAMPLE = """example:
  verna --setup --server ~/llama.cpp/build/bin/llama-server --model ~/models/qwen3-8b-q4_k_m.gguf
  verna --setup --embedding ~/models/nomic-embed-text-v1.5.Q8_0.gguf"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog='verna --setup', description=DESCRIPTION, epilog=EXAMPLE,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--setup', action='store_true', help='show or change the llama.cpp setup')
    p.add_argument('--server', metavar='PATH', help='the llama-server executable')
    p.add_argument('--backend', metavar='PATH',
                   help='GPU backend library, when it is a separate file (ggml-hip.dll on Windows; '
                        'a Linux build usually has it built in). "" removes it (not on Windows)')
    p.add_argument('--model', metavar='PATH', help='the chat model (GGUF)')
    p.add_argument('--embedding', metavar='PATH', help='embeddings model (GGUF) for memory search; "" removes it')
    p.add_argument('--context', type=int, metavar='TOKENS', help='context window to load the chat model with')
    p.add_argument('--port', type=int, metavar='N', help='local port for llama-server (default 18547)')
    return p


def changes(ns) -> dict:
    """The factory.update_settings fields these options set."""
    found = {}
    for option, field in (('server', 'executable'), ('backend', 'backend'), ('model', 'model'),
                          ('embedding', 'embedding_model')):
        value = getattr(ns, option)
        if value is not None:
            found[field] = os.path.expanduser(value) if value else ''
    if ns.context is not None:
        found['context'] = ns.context
    if ns.port is not None:
        found['port'] = ns.port
    return found


def status_lines(config: dict, path) -> list:
    from tools.llamacpp_backend import factory, settings
    profile = settings.chat_profile(config)
    embedding = config.get('embedding') or {}
    rows = [('settings', str(path)),
            ('server', config.get('executable') or '(not set)'),
            ('backend', config.get('backend') or ('(not set)' if factory.backend_required() else '(built in)')),
            ('model', profile.get('model') or '(not set)'),
            ('context', str(config.get('default_context', ''))),
            ('port', str(config.get('port', ''))),
            ('embedding', embedding.get('model') or '(none: memory search is keyword-only)')]
    lines = [f'  {name.ljust(10)} {value}' for name, value in rows]
    if config.get('model_metadata_error'):
        lines.append(f'  warning    the chat model could not be read: {config["model_metadata_error"]}')
    missing = [name for name, ok in (('--server', config.get('executable')), ('--model', profile.get('model')),
                                     ('--backend', config.get('backend') or not factory.backend_required()))
               if not ok]
    lines.append('Ready: the server starts with the next message.' if not missing
                 else 'Not ready yet: set ' + ', '.join(missing) + '.')
    return lines


def _library_holds(factory, model) -> None:
    """Models are chosen from the model library folder; make it the chosen model's folder
    unless that folder already holds it (the desktop sets it with a folder picker)."""
    from pathlib import Path
    path = Path(model).expanduser().resolve(strict=True)
    current = factory.configuration().get('models_directory')
    if not current or not path.is_relative_to(Path(current).resolve()):
        factory.set_models_directory(path.parent)


def run(argv: list, out=None) -> int:
    out = out or sys.stdout
    try:
        ns = build_parser().parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    from tools import inference_backend
    from tools.llamacpp_backend import factory
    wanted = changes(ns)
    if wanted:
        if inference_backend.name() != 'llamacpp':
            print('Note: the active backend is not llama.cpp; switch with /backend llamacpp.', file=out)
        try:
            if wanted.get('model'):
                _library_holds(factory, wanted['model'])
            factory.update_settings({**wanted, 'load': False})
        except (ValueError, OSError, RuntimeError) as exc:
            print(f'verna: setup not saved: {exc}', file=sys.stderr)
            return 1
        print('Saved. A Verna terminal that is already open uses it after /restart.', file=out)
    print('llama.cpp setup', file=out)
    for line in status_lines(factory.configuration(), factory.configuration_path()):
        print(line, file=out)
    return 0
