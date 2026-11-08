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
        self._status = {'ollama': {'state': 'pending'}}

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

    def stop(self):
        self._stop.set()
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
        from tools.llamacpp_backend.factory import configuration
        configuration()
        self._report("llamacpp", "configured", "llama.cpp preparado; modelo carregado sob demanda. Memória mantida no Ollama.")

    def _run(self):
        services = [("ollama", self._ensure_ollama)]
        if BACKEND == "llamacpp":
            services.append(("llamacpp", self._ensure_llamacpp))
        for name, ensure in services:
            if self._stop.is_set():
                break
            try:
                ensure()
            except (OSError, ValueError, RuntimeError) as exc:
                self._report(name, 'error', str(exc))
