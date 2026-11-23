"""Start local dependencies without blocking the window."""
import os
import threading
from pathlib import Path


class RuntimeServices:
    def __init__(self, root=None):
        self.root = Path(root or Path(__file__).resolve().parents[1])
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._started = False
        self._worker = None
        self._discord = None
        self._status = {'llamacpp': {'state': 'pending'}}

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
        from tools.inference_backend import shutdown
        shutdown()

    def _ensure_llamacpp(self):
        from tools.llamacpp_backend.factory import metadata, configuration
        from tools.model_config import MODEL, VISION_MODEL
        chat = metadata(MODEL)
        metadata(VISION_MODEL)
        if not chat['model']:
            self._report("llamacpp", "pending", "Escolha o runtime e um GGUF nas Configurações.")
            return
        config = configuration()
        detail = "llama.cpp preparado para chat; carregamento sob demanda."
        if config.get('embedding'):
            detail += " Embeddings configurados."
        self._report("llamacpp", "configured", detail)

    def _ensure_strata(self):
        from tools.inference_backend import load_config
        settings = load_config()['strata']
        if settings['url']:
            self._report('strata', 'configured', f"Strata em {settings['url']}; conecta sob demanda.")
        elif settings['preset']:
            self._report('strata', 'configured', f"Strata com o preset {settings['preset']}; inicia sob demanda.")
        else:
            self._report('strata', 'pending', 'Escolha um preset do Strata nas Configurações.')

    def _run(self):
        from tools.inference_backend import load_config
        # llama.cpp stays checked even with Strata active: embeddings always run on it.
        services = [("llamacpp", self._ensure_llamacpp)]
        if load_config()['backend'] == 'strata':
            services.append(('strata', self._ensure_strata))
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
