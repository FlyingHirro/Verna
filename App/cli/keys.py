"""Key handling for the Verna interactive terminal."""
import time
from typing import Callable

from prompt_toolkit.filters import Condition
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.key_binding.key_processor import KeyPress
from prompt_toolkit.keys import Keys

SHIFT_PRESSED = 0x0010
VK_RETURN = 0x0D
_PATCH_FLAG = '_verna_shift_enter'


def _shift_enter(ev) -> bool:
    return ev.VirtualKeyCode == VK_RETURN and bool(ev.KeyDown) and bool(ev.ControlKeyState & SHIFT_PRESSED)


def install_shift_enter() -> bool:
    """Make Shift+Enter yield Ctrl+J (newline) in prompt_toolkit's Win32 console readers.

    Both readers are patched: the legacy ConsoleInputReader, and Vt100ConsoleInputReader,
    which prompt_toolkit uses whenever the console accepts ENABLE_VIRTUAL_TERMINAL_INPUT
    (Windows Terminal, conhost on Windows 10/11, VS Code). The VT reader passes only the
    typed character on, so Shift+Enter would arrive as a plain '\\r' (submit); it now
    yields '\\n', which the VT parser maps to Ctrl+J.

    Returns False when the Win32 console readers are unavailable (non-Windows)."""
    try:
        from prompt_toolkit.input import win32
        legacy = win32.ConsoleInputReader
    except Exception:
        return False
    original = getattr(legacy, '_event_to_key_presses', None)
    if original is None:
        return False
    if not getattr(original, _PATCH_FLAG, False):
        def patched(self, ev):
            if _shift_enter(ev):
                return [KeyPress(Keys.ControlJ, '\n')]
            return original(self, ev)

        setattr(patched, _PATCH_FLAG, True)
        legacy._event_to_key_presses = patched
    vt100 = getattr(win32, 'Vt100ConsoleInputReader', None)
    original_keys = getattr(vt100, '_get_keys', None)
    if original_keys is not None and not getattr(original_keys, _PATCH_FLAG, False):
        def get_keys(self, read, input_records):
            for i in range(read.value):
                ir = input_records[i]
                if ir.EventType in win32.EventTypes:
                    ev = getattr(ir.Event, win32.EventTypes[ir.EventType])
                    if isinstance(ev, win32.KEY_EVENT_RECORD) and _shift_enter(ev):
                        yield '\n'
                        continue
                yield from original_keys(self, win32.DWORD(1), (ir,))

        setattr(get_keys, _PATCH_FLAG, True)
        vt100._get_keys = get_keys
    return True


def bindings(*, is_busy: Callable[[], bool], on_interrupt: Callable[[], None],
             on_exit: Callable[[], None], on_toggle_thinking: Callable[[], None],
             on_expand_tool: Callable[[], None]) -> KeyBindings:
    kb = KeyBindings()
    busy = Condition(lambda: bool(is_busy()))
    last_ctrl_c = [0.0]

    @kb.add('enter')
    def _submit(event):
        event.current_buffer.validate_and_handle()

    @kb.add('c-j')
    @kb.add('escape', 'enter')
    def _newline(event):
        event.current_buffer.insert_text('\n')

    @kb.add('escape', filter=busy)
    def _esc(event):
        on_interrupt()

    @kb.add('c-c')
    def _ctrl_c(event):
        if is_busy():
            on_interrupt()
            return
        if event.current_buffer.text:
            event.current_buffer.reset()
            last_ctrl_c[0] = 0.0
            return
        now = time.monotonic()
        if last_ctrl_c[0] and now - last_ctrl_c[0] <= 2.0:
            last_ctrl_c[0] = 0.0
            on_exit()
        else:
            last_ctrl_c[0] = now
            try:
                event.app.output.write('\r\n(press Ctrl+C again to exit)\r\n')
                event.app.output.flush()
            except Exception:
                pass

    @kb.add('c-d')
    def _ctrl_d(event):
        on_exit()

    @kb.add('c-t')
    def _ctrl_t(event):
        on_toggle_thinking()

    @kb.add('c-o')
    def _ctrl_o(event):
        on_expand_tool()

    return kb
