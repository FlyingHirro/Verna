"""Open local files, or Chromium windows placed in desktop quadrants."""
import os
import shutil
import subprocess
import time
from pathlib import Path
from tools.toolkit_support import schema, prop, result, path_arg
from tools.url_guard import validate_public_url

SCHEMA = schema("desktop_open", "Open a file in its default application, or a URL in Edge/Chrome in a screen quadrant. fresh_window defaults true; false reuses a browser window when available (Windows).", {
    "action": prop(enum=["file", "url"]), "path": prop(), "url": prop(),
    "quadrant": prop(enum=["top_left", "top_right", "bottom_left", "bottom_right"]),
    "fresh_window": prop("boolean"),
}, ["action"])


def _browser_exe():
    candidates = [os.environ.get("VERNA_BROWSER_EXE"), shutil.which("msedge"), shutil.which("chrome")]
    for root in (os.environ.get("PROGRAMFILES(X86)"), os.environ.get("PROGRAMFILES"), os.environ.get("LOCALAPPDATA")):
        if root:
            candidates += [str(Path(root) / "Microsoft/Edge/Application/msedge.exe"), str(Path(root) / "Google/Chrome/Application/chrome.exe")]
    return next((p for p in candidates if p and Path(p).is_file()), None)


def run(args):
    if args["action"] == "file":
        path = path_arg(args)
        if not path.exists():
            raise ValueError("file not found")
        if os.name == "nt":
            os.startfile(str(path))
        else:
            subprocess.Popen(["open" if __import__("sys").platform == "darwin" else "xdg-open", str(path)])
        return result({"opened": str(path)})
    if args["action"] != "url":
        raise ValueError("unknown action")
    url = args["url"]
    error = validate_public_url(url)
    if error:
        raise ValueError(error)
    if os.name != "nt":
        import webbrowser
        webbrowser.open(url, new=1 if args.get("fresh_window", True) else 0)
        return result({"opened": url, "positioned": False, "note": "Quadrants are supported on Windows"})
    import ctypes
    from ctypes import wintypes
    exe = _browser_exe()
    if not exe:
        raise ValueError("Edge/Chrome not found; set VERNA_BROWSER_EXE")
    user32 = ctypes.windll.user32
    rect = wintypes.RECT()
    user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0)
    width, height = (rect.right - rect.left)//2, (rect.bottom - rect.top)//2
    quadrant = args.get("quadrant", "top_right")
    if quadrant not in {"top_left", "top_right", "bottom_left", "bottom_right"}:
        raise ValueError("invalid quadrant")
    x = rect.left + (width if quadrant.endswith("right") else 0)
    y = rect.top + (height if quadrant.startswith("bottom") else 0)
    import psutil
    def windows():
        found = []
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def collect(hwnd, _):
            if not user32.IsWindowVisible(hwnd):
                return True
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            try:
                if Path(psutil.Process(pid.value).exe()).resolve() == Path(exe).resolve():
                    found.append(hwnd)
            except (psutil.Error, OSError):
                pass
            return True
        user32.EnumWindows(callback_type(collect), 0)
        return found
    before = set(windows())
    fresh = args.get("fresh_window", True)
    command = [exe, f"--window-position={x},{y}", f"--window-size={width},{height}"]
    if fresh:
        command.append("--new-window")
    subprocess.Popen(command + [url])
    hwnd = None
    for _ in range(40):
        available = windows()
        candidates = [h for h in available if h not in before] if fresh else available
        if candidates:
            hwnd = candidates[0]
            break
        time.sleep(.1)
    positioned = False
    if hwnd:
        user32.ShowWindow(wintypes.HWND(hwnd), 9)
        positioned = bool(user32.MoveWindow(wintypes.HWND(hwnd), x, y, width, height, True))
    return result({"opened": url, "quadrant": quadrant, "positioned": positioned})
