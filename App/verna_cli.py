"""`verna` terminal command: `bin\\verna.cmd` runs this file with the caller's folder as cwd.

Usage: verna [prompt] [-p] [--output-format text|json|stream-json] [-c] [-r [ID]]
             [--model NAME] [--effort LEVEL] [--permission LEVEL] [--auto]
             [--install-path] [--version]
       verna --replay [--limit N] [--case ID]

Interactive mode is the full-screen app (App/tui); ``-p`` runs one turn and prints the answer.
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
TEXTUAL_MISSING = ('Interactive mode needs the textual package. Install the requirements '
                   '(pip install -r requirements.txt) and run verna again, or use verna -p "...".')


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


def _notice(message):
    print(message, file=sys.stderr, flush=True)


class _EngineLog:
    """Where an engine owned by this process prints its diagnostics ([tool protocol],
    [inference empty], warm-up...): a log under DATA_DIR/cli-logs, opened on first write,
    so ``verna -p --output-format json | jq`` and the full-screen app only ever see CLI output."""

    def __init__(self):
        self._file = None
        self._failed = False

    def _open(self):
        if self._file is None and not self._failed:
            try:
                from tools.toolkit_support import DATA_DIR
                folder = Path(DATA_DIR) / 'cli-logs'
                folder.mkdir(parents=True, exist_ok=True)
                self._file = open(folder / f'verna-{os.getpid()}.log', 'a', encoding='utf-8', buffering=1)
            except OSError:
                self._failed = True  # Never let logging break the CLI: drop the text.
        return self._file

    def write(self, text):
        handle = self._open()
        if handle is not None:
            try:
                handle.write(text)
            except (OSError, ValueError):
                pass
        return len(text)

    def flush(self):
        if self._file is not None:
            try:
                self._file.flush()
            except (OSError, ValueError):
                pass

    def isatty(self):
        return False

    @property
    def encoding(self):
        return 'utf-8'

    def close(self):
        if self._file is not None:
            try:
                self._file.close()
            except OSError:
                pass
            self._file = None


def _piped(stdin):
    try:
        return stdin is not None and not stdin.isatty()
    except (ValueError, OSError):
        return False


def _exit_cleanly_on_signals():
    """Closing the terminal (SIGHUP) or `kill` (SIGTERM) ends Python without any cleanup by
    default. On Windows a job object still stops llama-server; elsewhere it runs in its own
    session and would keep the GPU until the next Verna start. As SystemExit, the normal exit
    path and the atexit handlers stop it."""
    if os.name == 'nt':
        return
    import signal

    def leave(signum, _frame):
        raise SystemExit(128 + signum)
    for signum in (signal.SIGHUP, signal.SIGTERM):
        try:
            if signal.getsignal(signum) == signal.SIG_DFL:
                signal.signal(signum, leave)
        except ValueError:  # Not the main thread (tests call main() from elsewhere).
            return


def _install_path():
    from App.cli import install
    folder = str(Path(PASTA_PROJETO_VERNA) / 'bin')
    if os.name != 'nt':
        return _install_link(install, Path(folder) / 'verna')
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


def _install_desktop():
    """Linux: the desktop window in the application menu (verna.desktop) and verna-desktop on PATH."""
    if os.name == 'nt':
        print('On Windows, start the desktop app with .venv\\Scripts\\python.exe App\\verna_ui_bridge.py.')
        return 0
    from App.cli import install
    launcher = Path(PASTA_PROJETO_VERNA) / 'bin' / 'verna-desktop'
    icon = Path(PASTA_PROJETO_VERNA) / 'App' / 'ui' / 'verna-logo.png'
    try:
        written = install.install_desktop_entry(launcher, icon)
    except OSError as exc:
        _error(f'could not write the application menu entry ({exc}).')
        return 1
    print('Added Verna to the application menu (verna.desktop).' if written
          else 'Verna is already in the application menu.')
    return _install_link(install, launcher, 'verna-desktop')


def _install_link(install, launcher, name='verna') -> int:
    folder = Path.home() / '.local' / 'bin'
    try:
        added = install.link_into_user_bin(str(launcher), folder, name)
    except OSError as exc:
        _error(f'could not link {name} into {folder} ({exc}).')
        return 1
    print(f'Linked {folder / name} -> {launcher}.' if added else f'{folder / name} already links to Verna.')
    if not install.on_path(folder):
        print(f'{folder} is not on your PATH yet: add  export PATH="$HOME/.local/bin:$PATH"  to ~/.profile '
              'and open a new terminal.')
    return 0


def _restart(lines) -> int:
    """Relaunch this process: the TUI's ``/restart`` leaves with ``App.tui.RESTART_EXIT_CODE`` once
    the Session and connection are closed, so the fresh process reads Verna's code from disk again.
    The new process keeps this terminal, and we wait for it and return its exit code: leaving
    first would give the shell its prompt back while the new TUI still reads the same console,
    so the shell would take keys and mouse reports as typed text."""
    from App.tui import RESTART_EXIT_CODE
    _notice('Restarting Verna…')
    try:
        import subprocess
        proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), *lines])
    except OSError as exc:
        _error(f'could not restart ({exc}). Close this terminal and run verna again.')
        return RESTART_EXIT_CODE
    while True:
        try:
            return proc.wait()
        except KeyboardInterrupt:  # Ctrl+C reaches the whole console; the new process handles it.
            continue


def _replay(options, engine_log=None) -> int:
    """``verna --replay``: the night shift runs its own cores (no engine connection); their
    diagnostics go to ``engine_log`` (default: the CLI log file), the summary to stdout."""
    from App import night_shift
    out = sys.stdout
    log = engine_log if engine_log is not None else _EngineLog()
    sys.stdout = log
    try:
        return night_shift.main(limit=options.limit, case_id=options.case, out=out)
    except KeyboardInterrupt:
        return 130
    finally:
        sys.stdout = out
        if isinstance(log, _EngineLog):
            log.close()


def main(argv=None, *, connect=None, folder=None, engine_log=None) -> int:
    """Run the CLI. With the real ``connect`` (None) this process may become the engine
    owner, so ``sys.stdout`` goes to ``engine_log`` (default: a log file) for the engine's
    prints while print mode and the full-screen app write to the real stdout. A ``/restart``
    exit relaunches this process with the same arguments."""
    _force_utf8()
    from App.cli import args
    lines = sys.argv[1:] if argv is None else list(argv)
    try:
        options = args.parse(lines)
    except SystemExit as exc:  # --help (0) or a usage error (2); argparse already printed.
        return exc.code if isinstance(exc.code, int) else 2
    if options.version:
        print(f'verna {VERSION}')
        return 0
    if options.setup_args is not None:
        from App.cli import setup
        return setup.run(options.setup_args)
    if options.install_path:
        return _install_path()
    if options.install_desktop:
        return _install_desktop()
    if options.replay:
        return _replay(options, engine_log)
    if options.print_mode and not (options.prompt or '').strip() and not _piped(sys.stdin):
        from App.cli.print_mode import NO_PROMPT
        _error(NO_PROMPT)
        return 2
    if options.print_mode and options.resume is True:
        _error('--resume needs a conversation id in print mode: verna -p "..." -r <id>.')
        return 2

    if connect is None:
        _exit_cleanly_on_signals()
    if engine_log is None and connect is None:
        engine_log = _EngineLog()
    out = sys.stdout
    if engine_log is not None:
        sys.stdout = engine_log
    try:
        code = _run(options, out, connect, folder)
    finally:
        if engine_log is not None:
            sys.stdout = out
            if isinstance(engine_log, _EngineLog):
                engine_log.close()
    try:
        from App.tui import RESTART_EXIT_CODE
    except ModuleNotFoundError:  # No TUI here, so nothing asked to be restarted.
        return code
    return _restart(lines) if code == RESTART_EXIT_CODE else code


def _run(options, out, connect, folder) -> int:
    """Connect, open the session and run print mode or the full-screen app on ``out`` (the real stdout)."""
    from App.cli.client import HostError, HostLost
    from App.cli.commands import DESKTOP_MODEL_NOTE, folder_notice, model_label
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
    except Exception as exc:  # A database lock or a permission error read as a raw traceback.
        _error(f'could not start the Verna engine: {type(exc).__name__}: {exc}')
        return 1
    session = None
    try:
        try:
            session = Session(connection, folder, options)

            def loading(path):
                _notice(f'Loading {model_label(path)}…')
                if getattr(connection, 'owner', None) == 'desktop':
                    _notice(DESKTOP_MODEL_NOTE)

            if options.model:
                session.select_model(options.model, on_loading=loading)
            if options.effort:
                session.set_effort(options.effort)
        except ValueError as exc:  # Bad --model, --effort or --resume id.
            _error(str(exc))
            return 2
        if options.print_mode:
            from App.cli import print_mode
            notice = folder_notice(session, getattr(session.client, 'folder', None))
            if notice:
                _notice(notice)
            return print_mode.run(options, session, out, sys.stdin)
        try:
            tui = importlib.import_module('App.tui')
        except ModuleNotFoundError as exc:
            if (exc.name or '').split('.')[0] != 'textual':
                raise
            _error(TEXTUAL_MISSING)
            return 1
        return tui.run_tui(session, options, stdout=out, connect=connect, session_factory=None)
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
