"""Start local dependencies without blocking the window."""
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
from urllib.parse import urlsplit

import httpx
from tools.toolkit_support import OLLAMA_BASE
from tools.model_config import BACKEND


class RuntimeServices:
    def __init__(self, root=None):
        self.root = Path(root or Path(__file__).resolve().parents[1])
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._started = False
        self._worker = None
        self._ollama_process = None
        self._discord = None
        self._status = {BACKEND: {'state': 'pending'}}

    def status(self):
        with self._lock:
            return {name: dict(value) for name, value in self._status.items()}

    def _report(self, name, state, detail):
        with self._lock:
            self._status[name] = {'state': state, 'detail': detail}
        print(f'[services] {name}: {detail}')

    def start(self):
        with self._lock:
            if self._started:
                return
            self._started = True
            self._stop.clear()
            self._worker = threading.Thread(target=self._run, name='verna-services', daemon=True)
            self._worker.start()

    def prepare_shutdown(self):
        """Disconnect remote ingress before the UI disappears or other cleanup."""
        self._stop.set()
        if self._discord:
            self._discord.stop()

    def stop(self):
        self.prepare_shutdown()
        worker = self._worker
        if worker and worker is not threading.current_thread():
            worker.join(timeout=1)
        if BACKEND == "llamacpp":
            from tools.llamacpp_backend.factory import shutdown
            shutdown()
        # Ollama is shared by other applications and remains available.

    @staticmethod
    def _ollama_ready():
        try:
            response = httpx.get(OLLAMA_BASE + '/api/version', timeout=1, follow_redirects=False)
            response.raise_for_status()
            data = response.json()
            return isinstance(data, dict) and isinstance(data.get('version'), str)
        except (httpx.HTTPError, ValueError):
            return False

    @staticmethod
    def _ollama_executable():
        found = shutil.which('ollama')
        if found:
            return found
        local = os.environ.get('LOCALAPPDATA')
        candidate = Path(local) / 'Programs/Ollama/ollama.exe' if local else None
        return str(candidate) if candidate and candidate.is_file() else None

    def _ensure_ollama(self):
        if self._ollama_ready():
            self._report('ollama', 'ready', 'Ollama já está disponível.')
            return
        parts = urlsplit(OLLAMA_BASE)
        if parts.hostname not in {'localhost', '127.0.0.1', '::1'} or parts.scheme != 'http':
            raise RuntimeError('Ollama configurado fora do HTTP local; não foi iniciado outro servidor.')
        executable = self._ollama_executable()
        if not executable:
            raise RuntimeError('Executável do Ollama não encontrado.')
        if self._stop.is_set():
            return
        log_dir = self.root / '.runtime'
        log_dir.mkdir(exist_ok=True)
        env = dict(os.environ)
        # The GUI client and the server must use the same local address/port.
        env['OLLAMA_HOST'] = parts.netloc
        with (log_dir / 'ollama.log').open('ab') as output:
            self._ollama_process = subprocess.Popen(
                [executable, 'serve'], cwd=self.root, stdin=subprocess.DEVNULL,
                stdout=output, stderr=output, env=env,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        deadline = time.monotonic() + 25
        while not self._stop.is_set() and time.monotonic() < deadline:
            if self._ollama_ready():
                self._report('ollama', 'ready', 'Ollama iniciado automaticamente.')
                return
            if self._ollama_process.poll() is not None:
                raise RuntimeError('Ollama encerrou durante a inicialização; consulte .runtime/ollama.log.')
            self._stop.wait(.25)
        if not self._stop.is_set():
            raise RuntimeError('Ollama ainda indisponível após 25 segundos; consulte .runtime/ollama.log.')



    def _ensure_llamacpp(self):
        from tools.llamacpp_backend.factory import metadata, configuration
        from tools.model_config import MODEL, VISION_MODEL
        metadata(MODEL)
        metadata(VISION_MODEL)
        if not configuration().get('embedding'):
            raise ValueError('Configure o modelo de embeddings no runtime llama.cpp.')
        self._report("llamacpp", "configured", "llama.cpp preparado para chat, visão e memória; carregamento sob demanda.")

    def _run(self):
        services = ([("llamacpp", self._ensure_llamacpp)] if BACKEND == 'llamacpp'
                    else [("ollama", self._ensure_ollama)])
        if os.getenv('VERNA_DISCORD_ENABLED', '').strip().lower() in {'1', 'true', 'yes'}:
            services.append(('discord', self._ensure_discord))
        for name, ensure in services:
            if self._stop.is_set():
                break
            try:
                ensure()
            except (OSError, ValueError, RuntimeError, ImportError) as exc:
                self._report(name, 'error', str(exc))

    def _ensure_discord(self):
        from App.discord_service import DiscordService
        self._discord = DiscordService(self.root, self._report)
        if self._stop.is_set():
            self._discord.stop()
            return
        self._discord.start()
