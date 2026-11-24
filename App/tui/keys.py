"""Shift+Enter (and Alt+Enter) as a newline key in Textual's Windows console input.

Textual 8.2's Windows driver reads the console itself: ``textual.drivers.win32.EventMonitor``
calls ``KERNEL32.ReadConsoleInputW`` and passes only each key record's ``UnicodeChar`` to its
xterm parser. Shift+Enter carries the same ``'\\r'`` as Enter, so it would send the message;
the Shift state is only in the record's ``dwControlKeyState``.

``install_shift_enter`` puts a thin proxy in place of ``win32.KERNEL32`` (looked up when the
input thread starts) whose ``ReadConsoleInputW`` rewrites Enter records with Shift or Alt held
to ``'\\n'``, which the parser reads as ``ctrl+j`` and the prompt inserts as a newline. This is
the same fix ``App/cli/keys.py`` applies to prompt_toolkit's console readers.
"""

SHIFT_PRESSED = 0x0010
LEFT_ALT_PRESSED = 0x0002
RIGHT_ALT_PRESSED = 0x0001
NEWLINE_MODIFIERS = SHIFT_PRESSED | LEFT_ALT_PRESSED | RIGHT_ALT_PRESSED
VK_RETURN = 0x0D
KEY_EVENT = 0x0001


def rewrite_records(records, count: int) -> None:
    """Turn the first ``count`` INPUT_RECORDs' Shift/Alt+Enter key-downs into ``'\\n'`` in place."""
    for i in range(count):
        record = records[i]
        if record.EventType != KEY_EVENT:
            continue
        key = record.Event.KeyEvent
        if (key.bKeyDown and key.wVirtualKeyCode == VK_RETURN
                and key.dwControlKeyState & NEWLINE_MODIFIERS):
            key.uChar.UnicodeChar = '\n'


class _Kernel32(object):
    """``kernel32`` with ``ReadConsoleInputW`` rewriting newline keys; everything else passes through."""

    def __init__(self, real):
        self._verna_real = real

    def __getattr__(self, name):
        return getattr(self._verna_real, name)

    def ReadConsoleInputW(self, handle, records_ref, length, count_ref):
        result = self._verna_real.ReadConsoleInputW(handle, records_ref, length, count_ref)
        try:
            rewrite_records(records_ref._obj, count_ref._obj.value)
        except AttributeError:  # Not byref() arguments: leave the records as they are.
            pass
        return result


def install_shift_enter() -> bool:
    """Patch Textual's Windows input so Shift+Enter / Alt+Enter arrive as a newline key.

    Call before the app starts (the input thread binds ``ReadConsoleInputW`` when it starts).
    Idempotent. Returns False when Textual's Windows driver is unavailable (non-Windows)."""
    try:
        from textual.drivers import win32
    except Exception:
        return False
    kernel32 = getattr(win32, 'KERNEL32', None)
    if kernel32 is None:
        return False
    if not isinstance(kernel32, _Kernel32):
        win32.KERNEL32 = _Kernel32(kernel32)
    return True
