"""Desktop app launching, master volume and screenshots.

Text reads, directory listings and file discovery are provided by file_ops.
Screenshots are saved for separate image analysis; they do not establish vision.
"""

import os
from datetime import datetime

from tools.toolkit_support import result

# --- open_app -------------------------------------------------------------

SCHEMA_OPEN_APP = {
    "type": "function",
    "function": {
        "name": "open_app",
        "description": (
            "Open an application, file, or folder on the user's PC, the same "
            "way double-clicking it in Explorer would. Accepts an app name "
            "already on PATH (e.g. 'notepad', 'calc') or a full path."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "App name, or full path to a file/folder to open",
                }
            },
            "required": ["name"],
        },
    },
}


def run_open_app(args: dict) -> str:
    name = str(args.get("name", "")).strip()
    if not name:
        return "Error: no app/path provided"

    try:
        if os.name == "nt":
            os.startfile(name)  # Windows-only
        else:
            _open_posix(name)
        return f"Opened '{name}'"
    except FileNotFoundError:
        return f"Error: '{name}' not found"
    except Exception as e:
        return f"Error opening '{name}': {type(e).__name__}: {e}"


def _open_posix(name):
    """A path opens in its default app; a command on PATH or an installed .desktop app starts."""
    import shlex
    import shutil
    from tools import desktop_os
    path = os.path.expanduser(name)
    if os.path.exists(path):
        desktop_os.open_path(path)
        return
    argv = shlex.split(name)
    if argv and shutil.which(argv[0]):
        desktop_os.start_detached(argv)
        return
    launcher = shutil.which("gtk-launch")
    desktop_id = name[:-len(".desktop")] if name.endswith(".desktop") else name
    if launcher and _desktop_entry_exists(desktop_id):
        desktop_os.start_detached([launcher, desktop_id])
        return
    raise FileNotFoundError(name)


def _desktop_entry_exists(desktop_id):
    data_home = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    dirs = [data_home] + (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    return any(os.path.isfile(os.path.join(d, "applications", desktop_id + ".desktop")) for d in dirs if d)


# --- volume_control ---------------------------------------------------------
# Requer: pip install pycaw comtypes
# pycaw expõe a Core Audio API do Windows — não é possível "faltar" um
# equivalente CLI nativo aqui como aconteceu com rocm-smi, essa é a rota certa.

try:
    from ctypes import cast, POINTER
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    _PYCAW_DISPONIVEL = True
except ImportError:
    _PYCAW_DISPONIVEL = False

SCHEMA_VOLUME_CONTROL = {
    "type": "function",
    "function": {
        "name": "volume_control",
        "description": (
            "Gets or sets the system's master volume, or mutes/unmutes it. "
            "Use when the user asks to check, raise, lower, set, mute, or "
            "unmute the system volume."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "acao": {
                    "type": "string",
                    "enum": ["get", "set", "mute", "unmute"],
                    "description": "Which volume operation to perform.",
                },
                "nivel": {
                    "type": "integer",
                    "description": "Volume level from 0 to 100. Required only when acao='set'.",
                },
            },
            "required": ["acao"],
        },
    },
}


def _obter_interface_volume():
    dispositivos = AudioUtilities.GetSpeakers()
    interface = dispositivos.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return cast(interface, POINTER(IAudioEndpointVolume))


def run_volume_control(args: dict) -> str:
    if os.name != "nt":
        return _volume_posix(args)
    if not _PYCAW_DISPONIVEL:
        return "pycaw não está instalado. Rode: pip install pycaw comtypes"

    acao = str(args.get("acao", "")).strip().lower()

    try:
        volume = _obter_interface_volume()
    except Exception as e:
        return f"Não foi possível acessar o controle de volume: {type(e).__name__}: {e}"

    if acao == "get":
        nivel_atual = volume.GetMasterVolumeLevelScalar()
        mudo = bool(volume.GetMute())
        return f"Volume atual: {round(nivel_atual * 100)}%{' (mudo)' if mudo else ''}"

    if acao == "set":
        nivel = args.get("nivel")
        if nivel is None:
            return "Nenhum nível foi fornecido. Use 'nivel' entre 0 e 100."
        try:
            nivel = int(nivel)
        except (TypeError, ValueError):
            return f"Nível inválido: '{nivel}'. Deve ser um número entre 0 e 100."

        nivel = max(0, min(100, nivel))
        volume.SetMasterVolumeLevelScalar(nivel / 100, None)
        return f"Volume ajustado para {nivel}%"

    if acao == "mute":
        volume.SetMute(1, None)
        return "Volume mudo."

    if acao == "unmute":
        volume.SetMute(0, None)
        return "Volume ativado (desmutado)."

    return "Ação inválida. Use 'get', 'set', 'mute' ou 'unmute'."


def _volume_posix(args: dict) -> str:
    """Linux: the default output through PipeWire (wpctl), else PulseAudio (pactl)."""
    import re
    import shutil
    import subprocess
    acao = str(args.get("acao", "")).strip().lower()
    if acao not in {"get", "set", "mute", "unmute"}:
        return "Ação inválida. Use 'get', 'set', 'mute' ou 'unmute'."
    nivel = None
    if acao == "set":
        if args.get("nivel") is None:
            return "Nenhum nível foi fornecido. Use 'nivel' entre 0 e 100."
        try:
            nivel = max(0, min(100, int(args.get("nivel"))))
        except (TypeError, ValueError):
            return f"Nível inválido: '{args.get('nivel')}'. Deve ser um número entre 0 e 100."

    def run(*argv):
        return subprocess.run(argv, capture_output=True, text=True, timeout=5, check=True).stdout

    try:
        if shutil.which("wpctl"):
            sink = "@DEFAULT_AUDIO_SINK@"
            if acao == "get":
                output = run("wpctl", "get-volume", sink)  # "Volume: 0.40 [MUTED]"
                match = re.search(r"Volume:\s*([\d.]+)", output)
                if not match:
                    return f"Não foi possível ler o volume: {output.strip()}"
                return f"Volume atual: {round(float(match.group(1)) * 100)}%{' (mudo)' if 'MUTED' in output else ''}"
            if acao == "set":
                run("wpctl", "set-volume", sink, f"{nivel / 100:.2f}")
            else:
                run("wpctl", "set-mute", sink, "1" if acao == "mute" else "0")
        elif shutil.which("pactl"):
            sink = "@DEFAULT_SINK@"
            if acao == "get":
                volume = re.search(r"(\d+)%", run("pactl", "get-sink-volume", sink))
                muted = "yes" in run("pactl", "get-sink-mute", sink).lower()
                return f"Volume atual: {volume.group(1) if volume else '?'}%{' (mudo)' if muted else ''}"
            if acao == "set":
                run("pactl", "set-sink-volume", sink, f"{nivel}%")
            else:
                run("pactl", "set-sink-mute", sink, "1" if acao == "mute" else "0")
        else:
            return "Nenhum controle de volume encontrado: instale wireplumber (wpctl) ou pulseaudio-utils (pactl)."
    except (OSError, subprocess.SubprocessError) as e:
        detail = getattr(e, "stderr", "") or ""
        return f"Não foi possível acessar o controle de volume: {type(e).__name__}: {e} {detail}".strip()
    return {"set": f"Volume ajustado para {nivel}%", "mute": "Volume mudo.",
            "unmute": "Volume ativado (desmutado)."}[acao]


# --- take_screenshot ---------------------------------------------------------
# Usa PIL.ImageGrab, que já vem com o Pillow — sem binário externo necessário.
# Só captura e salva; não há modelo de visão plugado ainda, então a Verna não
# "vê" o conteúdo, apenas gera o arquivo.

try:
    from PIL import ImageGrab  # noqa: F401  (availability check; capture is in tools.desktop_os)
    _PILLOW_DISPONIVEL = True
except ImportError:
    _PILLOW_DISPONIVEL = False

PASTA_SCREENSHOTS = os.path.join(
    os.path.expanduser("~"), "Desktop", "Verna", "screenshots"
)

SCHEMA_TAKE_SCREENSHOT = {
    "type": "function",
    "function": {
        "name": "take_screenshot",
        "description": (
            "Takes a screenshot of the entire screen and saves it to disk. "
            "IMPORTANT: this ONLY captures and saves the image file — it does "
            "NOT let Verna see or describe its contents. To actually see what's "
            "on screen, you MUST also call analyze_image with the path this "
            "tool returns. Never describe screen content based on this call alone."
        ),
        "parameters": {
            "type": "object",
            "properties": {},
        },
    },
}


def run_take_screenshot(args: dict) -> str:
    if not _PILLOW_DISPONIVEL:
        return "Pillow não está instalado. Rode: pip install Pillow"

    try:
        os.makedirs(PASTA_SCREENSHOTS, exist_ok=True)
    except OSError as e:
        return f"Não foi possível criar a pasta de screenshots: {type(e).__name__}: {e}"

    nome_arquivo = f"screenshot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
    caminho = os.path.join(PASTA_SCREENSHOTS, nome_arquivo)

    try:
        from tools import desktop_os
        imagem = desktop_os.grab_screen()  # Pillow's grab under Wayland sees only XWayland windows
        imagem.save(caminho)
    except Exception as e:
        return f"Erro ao capturar a tela: {type(e).__name__}: {e}"

    largura, altura = imagem.size
    return (
        f"Screenshot salvo em {caminho} ({largura}x{altura}). "
        f"You have NOT seen this image yet — this only saved the file. "
        f"To actually see what's on screen, call analyze_image with "
        f"path='{caminho}'. Never describe screen content without doing that first."
    )


# --- multi-tool registration ------------------------------------------------
# registry.py looks for SCHEMA/run first; when absent it falls back to
# SCHEMAS (list) + DISPATCH (name -> function) for files with multiple tools.

SCHEMAS = [
    SCHEMA_OPEN_APP,
    SCHEMA_VOLUME_CONTROL,
    SCHEMA_TAKE_SCREENSHOT,
]
DISPATCH = {
    "open_app": run_open_app,
    "volume_control": run_volume_control,
    "take_screenshot": run_take_screenshot,
}
