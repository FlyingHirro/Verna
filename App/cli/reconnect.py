"""Reconnect after the Verna engine went away (shared by the inline REPL and the full-screen app).

The lost Session is closed, a new connection is made (waiting for a closing owner when
``connect`` supports ``on_wait``), and a new Session reopens the same conversation with the
old Session's permission level and effort.
"""
import dataclasses
import inspect

from App.cli import commands


def _set(obj, name, value):
    try:
        setattr(obj, name, value)
    except AttributeError:
        pass


def _takes_on_wait(connect) -> bool:
    try:
        parameters = inspect.signature(connect).parameters
    except (TypeError, ValueError):
        return False
    return 'on_wait' in parameters or any(p.kind is p.VAR_KEYWORD for p in parameters.values())


def reconnect(old_session, options, *, connect, session_factory, on_wait=None):
    """Return a new Session on a new connection for ``old_session``'s folder and conversation.

    Raises whatever connecting or building the Session raised (the new connection is closed
    first). The caller owns the returned Session and its ``connection``."""
    old = old_session
    cid = commands.current_conversation(old)
    try:
        old.close()  # Stops its event reader; whoever made its connection still closes that.
    except Exception:
        pass
    if on_wait is not None and _takes_on_wait(connect):
        connection = connect(old.folder, on_wait=on_wait)
    else:
        connection = connect(old.folder)
    try:
        renewed = dataclasses.replace(options, prompt=None, print_mode=False, continue_latest=False,
                                      resume=str(cid) if cid is not None else None, model=None,
                                      autonomous=False, effort=old.effort, permission=old.permission)
        new = session_factory(connection, old.folder, renewed)
    except BaseException:
        try:
            connection.close()
        except Exception:
            pass
        raise
    _set(new, 'permission', old.permission)
    _set(new, 'effort', old.effort)
    return new
