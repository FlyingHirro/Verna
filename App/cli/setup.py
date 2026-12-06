"""`verna --setup`: choose the chat backend (llama.cpp or Strata) and its settings from a terminal.

The desktop app does this in Configurações; on Linux there is no desktop app, so this is the
way in. Every change is checked first and nothing is saved if one is wrong. llama.cpp changes
go through ``factory.update_settings`` without starting the server; Strata settings live in
config/inference.json (``tools.inference_backend``). The next message uses them.
"""
import argparse
import os
import sys

DESCRIPTION = """Choose the server that answers chat and its settings, then check the result.

With no options it shows the current setup. Everything given is checked before anything is
saved; nothing is saved if one of them is wrong. The server starts with the next message.

  llama.cpp  Verna starts llama-server with a GGUF model it is given.
  Strata     Verna uses a saved Strata preset; setup, downloads and tuning stay in Strata."""

EXAMPLE = """examples:
  verna --setup --server ~/llama.cpp/build/bin/llama-server --model ~/models/qwen3-8b-q4_k_m.gguf
  verna --setup --embedding ~/models/nomic-embed-text-v1.5.Q8_0.gguf
  verna --setup --use strata --strata-preset Office
  verna --setup --strata-url http://127.0.0.1:8080 --strata-key - < key.txt
  verna --setup --use llamacpp"""

BACKEND_NAMES = {'llamacpp': 'llama.cpp', 'strata': 'Strata'}
STRATA_TIMEOUT = 30


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog='verna --setup', description=DESCRIPTION, epilog=EXAMPLE,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--setup', action='store_true', help='show or change the setup')
    p.add_argument('--use', choices=('llamacpp', 'strata'),
                   help='which server answers chat (switching stops the other one first)')
    llama = p.add_argument_group('llama.cpp')
    llama.add_argument('--server', metavar='PATH', help='the llama-server executable')
    llama.add_argument('--backend', metavar='PATH',
                       help='GPU backend library, when it is a separate file (ggml-hip.dll on Windows; '
                            'a Linux build usually has it built in). "" removes it (not on Windows)')
    llama.add_argument('--model', metavar='PATH', help='the chat model (GGUF)')
    llama.add_argument('--embedding', metavar='PATH',
                       help='embeddings model (GGUF) for memory search, used with either backend; "" removes it')
    llama.add_argument('--context', type=int, metavar='TOKENS', help='context window to load the chat model with')
    llama.add_argument('--port', type=int, metavar='N', help='local port for llama-server (default 18547)')
    strata = p.add_argument_group('Strata')
    strata.add_argument('--strata-cli', metavar='PATH',
                        help='the strata command, when it is not on PATH; "" forgets it')
    strata.add_argument('--strata-preset', metavar='NAME',
                        help='saved Strata preset to run (started on the first message if it is not running); '
                             '"" uses whichever instance is running')
    strata.add_argument('--strata-url', metavar='URL',
                        help='use a Strata server already running on this computer at this address instead of '
                             'the CLI (http://127.0.0.1:PORT); "" forgets it')
    strata.add_argument('--strata-key', metavar='-',
                        help='API key for --strata-url, read from standard input when given as "-" (never typed '
                             'on the command line, where it would land in shell history); "" forgets it')
    return p


def changes(ns) -> dict:
    """The factory.update_settings (llama.cpp) fields these options set."""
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


def strata_changes(ns, stdin=None) -> dict:
    """The config/inference.json Strata fields these options set, checked; None forgets one.

    Raises ValueError with a message for the user. The preset is checked separately (it needs
    the CLI); here it is only trimmed.
    """
    from tools.strata_backend.cli import StrataError
    from tools.strata_backend.lifecycle import _base_url, _loopback
    found = {}
    if ns.strata_cli is not None:
        if ns.strata_cli.strip():
            path = os.path.abspath(os.path.expanduser(ns.strata_cli.strip()))
            if not os.path.isfile(path):
                raise ValueError(f'--strata-cli: {path} is not a file.')
            if os.name != 'nt' and not os.access(path, os.X_OK):
                raise ValueError(f'--strata-cli: {path} is not executable (chmod +x).')
            found['cli'] = path
        else:
            found['cli'] = None
    if ns.strata_preset is not None:
        found['preset'] = ns.strata_preset.strip() or None
    if ns.strata_url is not None:
        url = ns.strata_url.strip()
        if url:
            try:
                url = _loopback(_base_url(url))
            except (StrataError, ValueError) as exc:
                raise ValueError(f'--strata-url: Verna only talks to Strata on this computer '
                                 f'(http://127.0.0.1:PORT); got {ns.strata_url}.') from exc
        found['url'] = url or None
    if ns.strata_key is not None:
        if ns.strata_key == '-':
            key = (stdin or sys.stdin).readline().strip()
            if not key:
                raise ValueError('--strata-key -: no key on standard input.')
            found['api_key'] = key
        elif ns.strata_key == '':
            found['api_key'] = None
        else:
            raise ValueError('--strata-key: give "-" and pass the key on standard input '
                             '(verna --setup --strata-key - < key.txt), so it stays out of shell history.')
    return found


def _strata_listing(configured):
    """(presets, running, error) from the Strata CLI; error is a message when it cannot be asked."""
    from tools.strata_backend import cli
    try:
        cli.locate(configured)
        return cli.presets(configured), cli.running(configured), None
    except (cli.StrataError, OSError) as exc:
        return [], [], str(exc)


def _check_preset(preset, presets, error):
    if error:
        raise ValueError(f'--strata-preset: could not ask Strata for its presets: {error}')
    names = [row.get('name') for row in presets if row.get('name')]
    if preset not in names:
        known = ', '.join(names) if names else 'none saved yet (create one in the Strata app)'
        raise ValueError(f'--strata-preset: Strata has no preset named "{preset}". Saved presets: {known}.')


def _live_verna():
    """The pid of a running Verna terminal or desktop app, if any (it would keep using its model)."""
    try:
        from App import local_host
        data = local_host.read_registration(local_host.REGISTRATION)
    except Exception:  # noqa: BLE001  An unreadable registration must not block setup.
        return None
    return data.get('pid') if data and data.get('pid') != os.getpid() else None


def status_lines(config: dict, path) -> list:
    """The llama.cpp settings."""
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


def strata_status_lines(strata: dict, path, listing) -> list:
    """The Strata settings and, from the CLI, its presets and running instances."""
    from tools.strata_backend import cli
    from tools.strata_backend.lifecycle import preset_slug
    presets, running, error = listing
    try:
        found = str(cli.locate(strata['cli']))
    except cli.StrataError:
        found = None
    rows = [('settings', str(path)),
            ('cli', found or '(not found: install Strata or set --strata-cli)'),
            ('preset', strata['preset'] or '(none: use whichever instance is running)')]
    if strata['url']:
        rows += [('url', strata['url']), ('api key', 'set' if strata['api_key'] else '(none)')]
    lines = [f'  {name.ljust(10)} {value}' for name, value in rows]
    if found and error:
        lines.append(f'  warning    Strata did not answer: {error}')
    for row in presets:
        if not row.get('name'):
            continue
        facts = ', '.join(str(v) for v in (row.get('model'), row.get('context') and f'{row["context"]} tokens')
                          if v)
        mark = '*' if row['name'] == strata['preset'] else ' '
        lines.append(f'  {"presets" if row is presets[0] else "":10} {mark} {row["name"]}'
                     + (f'  ({facts})' if facts else ''))
    if found and not error and not presets:
        lines.append('  presets    (none saved yet: create one in the Strata app)')
    live = [row for row in running if row.get('state') in ('ready', 'starting')]
    for row in live:
        lines.append(f'  {"running" if row is live[0] else "":10}   {row.get("name")} ({row.get("state")}) '
                     f'at {row.get("url")}')
    if strata['url']:
        lines.append('Ready: Verna connects to that address with the next message.')
    elif not found:
        lines.append('Not ready yet: install Strata or set --strata-cli.')
    elif error:
        lines.append('Not ready yet: Strata does not answer (see the warning).')
    elif strata['preset']:
        chosen = preset_slug(strata['preset'])
        others = [row.get('name') for row in live if row.get('name') != chosen]
        if any(row.get('name') == chosen for row in live):
            lines.append('Ready: the preset is running; Verna connects with the next message.')
        elif others:
            lines.append(f'Not ready: Strata is running {", ".join(others)}, and Verna never starts a second '
                         'model beside it. Stop it in Strata or choose its preset.')
        else:
            lines.append('Ready: Verna starts the preset with the next message.')
    elif any(row.get('state') == 'ready' for row in live):
        lines.append('Ready: Verna uses the running instance with the next message.')
    else:
        lines.append('Not ready yet: nothing is running; choose --strata-preset or start a model in Strata.')
    return lines


def _library_holds(factory, model) -> None:
    """Models are chosen from the model library folder; make it the chosen model's folder
    unless that folder already holds it (the desktop sets it with a folder picker)."""
    from pathlib import Path
    path = Path(model).expanduser().resolve(strict=True)
    current = factory.configuration().get('models_directory')
    if not current or not path.is_relative_to(Path(current).resolve()):
        factory.set_models_directory(path.parent)


def _save(ns, wanted, strata_wanted, out):
    """Check everything, then save: llama.cpp settings, Strata settings, then the switch."""
    from tools import inference_backend
    from tools.llamacpp_backend import factory
    config = inference_backend.load_config()
    current = config['backend']
    target = ns.use or current
    merged = {**config['strata'], **strata_wanted}
    listing = None
    if strata_wanted.get('preset'):
        listing = _strata_listing(merged['cli'])
        presets, _running, error = listing
        _check_preset(strata_wanted['preset'], presets, error)
    pid = _live_verna()
    if pid and (target != current or 'preset' in strata_wanted and target == 'strata'):
        raise RuntimeError(f'Verna is running (pid {pid}) and would keep its model loaded. Switch with '
                           '/backend or /model there, or close it and run this again.')
    if wanted:
        if wanted.get('model'):
            _library_holds(factory, wanted['model'])
        factory.update_settings({**wanted, 'load': False})
    if strata_wanted:
        config['strata'] = merged
        inference_backend.save_config(config)
    if target != current or 'preset' in strata_wanted:
        inference_backend.switch(target, merged['preset'] or '')
    if target != current:
        print(f'Chat now uses {BACKEND_NAMES[target]}.', file=out)
    return listing


def run(argv: list, out=None, stdin=None) -> int:
    out = out or sys.stdout
    try:
        ns = build_parser().parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    from tools import inference_backend
    from tools.llamacpp_backend import factory
    wanted = changes(ns)
    listing = None
    try:
        strata_wanted = strata_changes(ns, stdin)
        if wanted or strata_wanted or ns.use:
            listing = _save(ns, wanted, strata_wanted, out)
            print('Saved. A Verna terminal that is already open uses it after /restart.', file=out)
    except (ValueError, OSError, RuntimeError) as exc:
        print(f'verna: setup not saved: {exc}', file=sys.stderr)
        return 1
    config = inference_backend.load_config()
    backend = config['backend']
    other = 'llamacpp' if backend == 'strata' else 'strata'
    print(f'Chat backend: {BACKEND_NAMES[backend]} (switch with --use {other})', file=out)
    print(file=out)
    print('llama.cpp' + ('' if backend == 'llamacpp' else ' (embeddings for memory search only)'), file=out)
    llama_lines = status_lines(factory.configuration(), factory.configuration_path())
    for line in llama_lines if backend == 'llamacpp' else llama_lines[:-1]:  # Ready/Not ready: chat only.
        print(line, file=out)
    print(file=out)
    strata_asked = any(getattr(ns, name) is not None for name in
                       ('strata_cli', 'strata_preset', 'strata_url', 'strata_key'))
    if backend == 'strata' or strata_asked:
        print('Strata', file=out)
        if config['strata']['url']:
            listing = [], [], None  # The manual address replaces the CLI; do not ask it.
        elif listing is None:
            listing = _strata_listing(config['strata']['cli'])
        for line in strata_status_lines(config['strata'], inference_backend.config_path(), listing):
            print(line, file=out)
    else:
        print('Strata: not in use (verna --setup --use strata).', file=out)
    return 0
