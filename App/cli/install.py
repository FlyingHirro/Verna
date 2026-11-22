"""Add the verna bin folder to the per-user PATH."""
import ctypes

try:
    import winreg
except ImportError:  # non-Windows
    winreg = None


def _norm(entry: str) -> str:
    return entry.strip().rstrip("\\/").lower()


def _broadcast_environment_change() -> None:
    result = ctypes.c_ulong()
    ctypes.windll.user32.SendMessageTimeoutW(
        0xFFFF, 0x1A, 0, "Environment", 0x2, 5000, ctypes.byref(result))


def add_to_user_path(folder: str, registry=winreg) -> bool:
    """Append folder to HKCU\\Environment\\Path. Returns False if already present."""
    key = registry.OpenKey(registry.HKEY_CURRENT_USER, "Environment", 0,
                           registry.KEY_READ | registry.KEY_SET_VALUE)
    try:
        try:
            current, _kind = registry.QueryValueEx(key, "Path")
        except FileNotFoundError:
            current = ""
        entries = [e for e in current.split(";") if e.strip()]
        if _norm(folder) in {_norm(e) for e in entries}:
            return False
        entries.append(folder.rstrip("\\/") if len(folder) > 3 else folder)
        registry.SetValueEx(key, "Path", 0, registry.REG_EXPAND_SZ, ";".join(entries))
    finally:
        registry.CloseKey(key)
    if registry is winreg:
        _broadcast_environment_change()
    return True
