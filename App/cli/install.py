"""Put `verna` on the user's PATH: the bin folder in HKCU\\Environment\\Path on Windows, a link in
~/.local/bin elsewhere."""
import ctypes
import os
from pathlib import Path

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


def link_into_user_bin(launcher: str, bin_dir=None) -> bool:
    """Link the POSIX launcher as ~/.local/bin/verna (the per-user bin folder most Linux
    distributions put on PATH). Returns False if that link is already there.

    Raises FileExistsError when another file named verna is in the way: it is not replaced."""
    target = Path(launcher).resolve()
    folder = Path(bin_dir) if bin_dir else Path.home() / '.local' / 'bin'
    folder.mkdir(parents=True, exist_ok=True)
    link = folder / 'verna'
    if link.is_symlink() and link.resolve() == target:
        return False
    if link.exists() or link.is_symlink():
        raise FileExistsError(f'{link} already exists and is not a link to {target}')
    link.symlink_to(target)
    return True


def on_path(folder) -> bool:
    wanted = Path(folder).resolve()
    return any(entry and Path(entry).expanduser().resolve() == wanted
               for entry in os.environ.get('PATH', '').split(os.pathsep))
