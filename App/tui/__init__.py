"""Full-screen terminal app for `verna` (Textual): the only interactive mode."""
import sys

import textual  # noqa: F401  Missing dependency fails here, so verna_cli can say to install requirements.

RESTART_EXIT_CODE = 82  # /restart: this process leaves with it, and verna_cli relaunches itself.


def run_tui(session, options, *, stdout=None, connect=None, session_factory=None) -> int:
    """Run the full-screen app on ``session`` until the user leaves; returns the exit code.

    ``stdout`` is the real terminal when ``sys.stdout`` was redirected to the engine log (an
    engine owned by this process prints there); Textual draws on the console itself, and
    prints made while it runs are forwarded to that log.
    """
    import os
    from App.tui import glyphs
    from App.tui.app import VernaApp
    glyphs.use_ascii(bool(getattr(options, 'ascii', False)) or glyphs.ascii_wanted(os.environ, sys.platform))
    from App.tui.keys import install_shift_enter
    install_shift_enter()  # Before the input thread starts: Shift+Enter = newline on Windows.
    engine_log = sys.stdout if stdout is not None and sys.stdout is not stdout else None
    app = VernaApp(session, options, connect=connect, session_factory=session_factory, engine_log=engine_log)
    from App.tui.app import crash_log_path, prune_logs
    prune_logs()
    try:
        app.run()
    except Exception as exc:  # Outside Textual's own handler (driver, startup): log it too.
        from App.tui.app import log_crash
        log_crash(exc)
        print(f'verna: the app crashed; the traceback is in {crash_log_path()}', file=sys.stderr)
        raise
    finally:
        # Sessions made by reconnecting, and their connections (the caller closes its own).
        for made in getattr(app, 'created', ()):
            for close in (getattr(made, 'close', None), getattr(getattr(made, 'connection', None), 'close', None)):
                try:
                    close and close()
                except Exception:
                    pass
    if getattr(app, 'crashed', False):  # Textual's traceback scrolls away; say where the copy is.
        print(f'verna: the app crashed; the traceback is in {crash_log_path()}', file=sys.stderr)
    code = app.return_code
    return code if isinstance(code, int) else 0
