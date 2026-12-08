"""Operating-system integration for the desktop app: open, reveal, notify, file dialogs.

The desktop window runs on Windows (WebView2) and on Linux (GTK + WebKitGTK through
pywebview). Everything that differs between the two lives here, so the bridge and the
workspace actions call one function and never branch on the platform themselves.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

WINDOWS = os.name == 'nt'
ICON = Path(__file__).resolve().parents[1] / 'App' / 'ui' / 'verna-logo.png'
NOTIFY_TIMEOUT_MS = 0  # 0: the notification stays until dismissed, like a long Windows toast.


def platform_name():
    """'windows', 'linux' or 'macos': what the UI uses to pick its wording."""
    if WINDOWS:
        return 'windows'
    return 'macos' if sys.platform == 'darwin' else 'linux'


def start_detached(argv):
    """Start a program (file manager, viewer, app) in its own session; never waits for it."""
    subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True, close_fds=True)


def open_path(path):
    """Open a file or folder in its default application."""
    path = str(Path(path))
    if WINDOWS:
        os.startfile(path)  # Windows-only branch
        return
    opener = 'open' if sys.platform == 'darwin' else shutil.which('xdg-open')
    if not opener:
        raise RuntimeError('xdg-open não foi encontrado; instale xdg-utils para abrir arquivos.')
    start_detached([opener, path])


def reveal_path(path):
    """Show a file selected in the file manager (its folder when that is not possible)."""
    path = Path(path)
    if WINDOWS:
        subprocess.Popen(['explorer.exe', '/select,', str(path)])
        return
    if sys.platform == 'darwin':
        start_detached(['open', '-R', str(path)])
        return
    try:  # The freedesktop file-manager interface selects the file (Nautilus, Dolphin, Thunar, Nemo...).
        _session_bus_call('org.freedesktop.FileManager1', '/org/freedesktop/FileManager1',
                          'org.freedesktop.FileManager1', 'ShowItems', ('(ass)', ([path.as_uri()], '')))
        return
    except Exception:
        pass
    open_path(path.parent)


def _session_bus_call(name, obj, interface, method, parameters, reply='()', timeout_ms=3000):
    from gi.repository import Gio, GLib
    signature, values = parameters
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    result = bus.call_sync(name, obj, interface, method, GLib.Variant(signature, values),
                           GLib.VariantType.new(reply), Gio.DBusCallFlags.NONE, timeout_ms, None)
    return result.unpack()


def notify(item):
    """A system notification for a reminder; raises when none could be shown."""
    if WINDOWS:
        from App.reminder_service import windows_toast
        windows_toast(item)
        return 'windows'
    title = str(item.get('title') or 'Lembrete da Verna')
    body = str(item.get('texto') or '')[:1000]
    hint = item.get('hint', 'Abra Lembretes na Verna para concluir ou adiar.')
    if hint:
        body = f'{body}\n\n{hint}' if body else str(hint)
    try:  # org.freedesktop.Notifications: every Linux desktop and notification daemon (mako, dunst, swaync...).
        hints = {'desktop-entry': _variant('s', 'verna'), 'urgency': _variant('y', 1)}
        if ICON.is_file():
            hints['image-path'] = _variant('s', str(ICON))
        _session_bus_call('org.freedesktop.Notifications', '/org/freedesktop/Notifications',
                          'org.freedesktop.Notifications', 'Notify',
                          ('(susssasa{sv}i)', ('Verna', 0, str(ICON) if ICON.is_file() else '', title, body,
                                               [], hints, NOTIFY_TIMEOUT_MS)), reply='(u)')
        return 'desktop'
    except ImportError:
        pass  # No PyGObject (terminal-only install): try the command-line client.
    except Exception as exc:
        raise RuntimeError(f'O serviço de notificações não respondeu: {exc}') from exc
    sender = shutil.which('notify-send')
    if not sender:
        raise RuntimeError('Nenhum serviço de notificações: instale libnotify (notify-send) ou um daemon de notificações.')
    argv = [sender, '--app-name=Verna', '--expire-time=0']
    if ICON.is_file():
        argv.append(f'--icon={ICON}')
    result = subprocess.run(argv + ['--', title, body], capture_output=True, timeout=15)
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors='replace')[:1500] or 'notify-send falhou')
    return 'desktop'


def wayland():
    return not WINDOWS and sys.platform != 'darwin' and bool(os.environ.get('WAYLAND_DISPLAY'))


# Command-line capture tools in the order they are tried under Wayland: grim (wlroots compositors:
# Hyprland, Sway, river...), spectacle (KDE), gnome-screenshot (GNOME). Each writes a PNG to the path.
WAYLAND_CAPTURE = (('grim', []), ('spectacle', ['-n', '-b', '-f', '-o']), ('gnome-screenshot', ['-f']))


def grab_screen():
    """The whole desktop as a Pillow image.

    Under Wayland, Pillow's own grab connects to XWayland and returns only X11 windows (the rest
    is black), so a compositor-aware tool takes the picture instead.
    """
    from PIL import Image, ImageGrab
    if not wayland():
        return ImageGrab.grab()
    import tempfile
    for name, options in WAYLAND_CAPTURE:
        program = shutil.which(name)
        if not program:
            continue
        handle, target = tempfile.mkstemp(suffix='.png', prefix='verna-screen-')
        os.close(handle)
        try:
            result = subprocess.run([program, *options, target], capture_output=True, timeout=20)
            if result.returncode == 0 and os.path.getsize(target):
                with Image.open(target) as image:
                    image.load()
                    return image.copy()
            failure = result.stderr.decode(errors='replace').strip()[:500]
        finally:
            try:
                os.unlink(target)
            except OSError:
                pass
        raise RuntimeError(f'{name} não capturou a tela: {failure or "saída vazia"}')
    raise RuntimeError('Nenhuma ferramenta de captura para Wayland: instale grim (Hyprland/Sway), '
                       'spectacle (KDE) ou gnome-screenshot (GNOME).')


def _variant(signature, value):
    from gi.repository import GLib
    return GLib.Variant(signature, value)


def file_types(kind):
    """pywebview file-dialog filters for one model-settings file kind, or None when unknown."""
    if kind in {'projector', 'draft_model', 'embedding_model'}:
        label = {'projector': 'Projetor de visão', 'draft_model': 'Modelo draft',
                 'embedding_model': 'Modelo de embeddings'}[kind]
        return (f'{label} (*.gguf)',)
    # pywebview accepts only 'Words (*.ext;*.ext)': no hyphen in the label ('llama-server (*.exe)'
    # raised ValueError before the dialog opened, on Windows too).
    if kind == 'executable':
        # Linux builds have no extension, so any extension filter would hide them.
        return ('llama server (*.exe)',) if WINDOWS else ('Todos os arquivos (*)',)
    if kind == 'backend':
        return ('Backend GPU (*.dll)',) if WINDOWS else ('Backend GPU (*.so;*.so.*)', 'Todos os arquivos (*)')
    return None
