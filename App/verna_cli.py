"""`verna` terminal command: `bin\\verna.cmd` runs this file with the caller's folder as cwd.

Usage: verna [prompt] [-p] [--output-format text|json|stream-json] [-c] [-r [ID]]
             [--model NAME] [--effort LEVEL] [--permission LEVEL] [--auto]
             [--install-path] [--version]
"""
import importlib
import os
import sys
from pathlib import Path

# Run as a script, sys.path[0] is App/; imports below need the folder that contains App/ and tools/.
PASTA_PROJETO_VERNA = str(Path(__file__).resolve().parent.parent)
if PASTA_PROJETO_VERNA not in sys.path:
    sys.path.insert(0, PASTA_PROJETO_VERNA)

VERSION = '0.1.0'


def _force_utf8():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, 'reconfigure', None)
        if reconfigure:
            try:
                reconfigure(encoding='utf-8')
            except (ValueError, OSError):
                pass


def _error(message):
    print(f'verna: {message}', file=sys.stderr)


def _piped(stdin):
    try:
        return stdin is not None and not stdin.isatty()
    except (ValueError, OSError):
        return False


def _install_path():
    from App.cli import install
    folder = str(Path(PASTA_PROJETO_VERNA) / 'bin')
    try:
        added = install.add_to_user_path(folder)
    except OSError as exc:
        _error(f'could not update your user PATH ({exc}).')
        return 1
    if added:
        print(f'Added {folder} to your user PATH. Open a new terminal to use verna.')
    else:
        print(f'{folder} is already on your user PATH.')
    return 0


def main(argv=None, *, connect=None, folder=None) -> int:
    _force_utf8()
    from App.cli import args
    try:
        options = args.parse(sys.argv[1:] if argv is None else argv)
    except SystemExit as exc:  # --help (0) or a usage error (2); argparse already printed.
        return exc.code if isinstance(exc.code, int) else 2
    if options.version:
        print(f'verna {VERSION}')
        return 0
    if options.install_path:
        return _install_path()
    if options.print_mode and not (options.prompt or '').strip() and not _piped(sys.stdin):
        from App.cli.print_mode import NO_PROMPT
        _error(NO_PROMPT)
        return 2
    if options.print_mode and options.resume is True:
        _error('--resume needs a conversation id in print mode: verna -p "..." -r <id>.')
        return 2

    from App.cli.client import HostError, HostLost
    from App.cli.session import Session
    if connect is None:
        from App.cli.bootstrap import connect
    folder = folder or os.getcwd()
    try:
        connection = connect(folder)
    except HostLost as exc:
        _error(str(exc))
        return 1
    except KeyboardInterrupt:
        return 130
    session = None
    try:
        try:
            session = Session(connection, folder, options)
            if options.model:
                session.select_model(options.model)
            if options.effort:
                session.set_effort(options.effort)
        except ValueError as exc:  # Bad --model, --effort or --resume id.
            _error(str(exc))
            return 2
        if options.print_mode:
            from App.cli import print_mode
            return print_mode.run(options, session, sys.stdout, sys.stdin)
        try:
            repl = importlib.import_module('App.cli.repl')
        except ModuleNotFoundError as exc:
            if exc.name != 'App.cli.repl':
                raise
            print('Interactive mode is not available yet.', file=sys.stderr)
            return 1
        return repl.run(session, options)
    except (HostLost, HostError) as exc:
        _error(str(exc))
        return 1
    except KeyboardInterrupt:
        return 130
    finally:
        try:
            if session is not None:
                session.close()
        finally:
            connection.close()


if __name__ == '__main__':
    sys.exit(main())
