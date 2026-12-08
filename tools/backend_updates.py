"""Check and install updates for both inference backends.

llama.cpp: official ggml-org builds. They are tagged b<N> and published as prereleases,
so `releases/latest` (v1.0.0) is the wrong source; the newest b<N> with a ROCm build for
this system wins (a Windows zip, or an Ubuntu tar.gz on Linux, which needs ROCm installed). A new build goes into its own folder, is test-started, and only then becomes
the configured runtime; older folders stay for rollback.

Strata: its own signed `strata update` (engine + control; the desktop app updates itself).
"""
import hashlib
import os
import re
import shutil
import subprocess
import tarfile
import threading
import zipfile
from pathlib import Path

import httpx

RELEASES_URL = 'https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10'
PLATFORM = 'windows' if os.name == 'nt' else 'linux'
# Per system: the release asset, the server and HIP backend file names inside it.
BUILDS = {
    'windows': {'asset': re.compile(r'^llama-b(\d+)-bin-win-rocm-[\d.]+-x64\.zip$'), 'suffix': '.zip',
                'server': 'llama-server.exe', 'backend': 'ggml-hip.dll', 'label': 'Windows ROCm'},
    'linux': {'asset': re.compile(r'^llama-b(\d+)-bin-ubuntu-rocm-[\d.]+-x64\.tar\.gz$'), 'suffix': '.tar.gz',
              'server': 'llama-server', 'backend': 'libggml-hip.so', 'label': 'Linux ROCm'},
}
FOLDER = re.compile(r'^llamacpp-rocm-b(\d+)$')
_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


class UpdateError(RuntimeError):
    """An update failed; nothing was switched. The message is shown in Settings."""


def _http():
    return httpx.Client(timeout=httpx.Timeout(60, connect=15), follow_redirects=True,
                        headers={'User-Agent': 'verna-updater', 'Accept': 'application/vnd.github+json'})


# --- llama.cpp ----------------------------------------------------------------

def llamacpp_installed(executable):
    try:
        result = subprocess.run([str(executable), '--version'], capture_output=True, text=True,
                                encoding='utf-8', errors='replace', timeout=20, creationflags=_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UpdateError(f'O llama-server não iniciou: {exc}') from exc
    match = re.search(r'build (\d+), commit (\w+)', (result.stdout or '') + (result.stderr or ''))
    if result.returncode or not match:
        tail = (result.stderr or result.stdout or '').strip().splitlines()[-2:]
        raise UpdateError('O llama-server não iniciou' + (': ' + ' '.join(tail) if tail else '.'))
    return {'build': int(match[1]), 'commit': match[2]}


def llamacpp_latest(http_factory=_http):
    try:
        with http_factory() as http:
            response = http.get(RELEASES_URL)
            response.raise_for_status()
            listing = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise UpdateError(f'Não consegui consultar as versões do llama.cpp no GitHub: {exc}') from exc
    candidates = []
    for release in listing:
        tag = re.fullmatch(r'b(\d+)', release.get('tag_name') or '')
        if not tag:
            continue
        for item in release.get('assets') or []:
            match = BUILDS[PLATFORM]['asset'].match(item.get('name') or '')
            digest = item.get('digest') or ''
            if match and digest.startswith('sha256:'):
                candidates.append({'build': int(tag[1]), 'tag': release['tag_name'], 'asset': item['name'],
                                   'url': item['browser_download_url'], 'size': item.get('size'),
                                   'sha256': digest.removeprefix('sha256:')})
    if not candidates:
        raise UpdateError(f"Nenhuma versão do llama.cpp para {BUILDS[PLATFORM]['label']} foi encontrada no GitHub.")
    return max(candidates, key=lambda candidate: candidate['build'])


def _find(folder, name):
    return next(iter(sorted(folder.rglob(name))), None)


def _extract(archive, target):
    root = target.resolve()
    def check(names):
        for member in names:
            destination = (root / member).resolve()
            if destination != root and root not in destination.parents:
                raise UpdateError('O pacote do llama.cpp tem caminhos inválidos. Nada foi alterado.')
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as bundle:
            check(bundle.namelist())
            bundle.extractall(root)
        return
    try:
        with tarfile.open(archive, 'r:*') as bundle:
            check(bundle.getnames())
            # 'data' refuses links out of the folder and device files, and keeps the execute bit.
            bundle.extractall(root, filter='data')
    except tarfile.TarError as exc:
        raise UpdateError(f'O pacote do llama.cpp não pôde ser extraído: {exc}. Nada foi alterado.') from exc


def _use(executable, backend, build):
    found = llamacpp_installed(executable)['build']
    if found != build:
        raise UpdateError(f'O llama-server novo informou o build {found}, esperado {build}.')
    from tools.llamacpp_backend.factory import update_settings
    update_settings({'executable': str(executable), 'backend': str(backend or ''), 'load': False})


def _configured_inside(folder):
    """Whether the saved llama.cpp config already points into this folder (then it must stay)."""
    try:
        from tools.llamacpp_backend.factory import configuration
        executable = configuration().get('executable')
    except Exception:  # Unreadable config: keeping the folder is the safe side.
        return True
    if not executable:
        return False
    root = Path(folder).resolve()
    return root in Path(executable).resolve().parents


def llamacpp_install(release, runtime_root, progress, http_factory=_http):
    runtime_root = Path(runtime_root)
    runtime_root.mkdir(parents=True, exist_ok=True)
    build = release['build']
    target = runtime_root / f'llamacpp-rocm-b{build}'
    archive = runtime_root / f".download-b{build}{BUILDS[PLATFORM]['suffix']}"
    created = not target.exists()
    try:
        if created:
            digest, done, total, shown = hashlib.sha256(), 0, release.get('size') or 0, -10
            progress(f'Baixando o llama.cpp b{build}…')
            try:
                with http_factory() as http, http.stream('GET', release['url']) as response:
                    response.raise_for_status()
                    with archive.open('wb') as file:
                        for chunk in response.iter_bytes(1024 * 1024):
                            file.write(chunk)
                            digest.update(chunk)
                            done += len(chunk)
                            if total and done * 100 // total >= shown + 10:
                                shown = done * 100 // total
                                progress(f'Baixando o llama.cpp b{build}… {shown}%')
            except httpx.HTTPError as exc:
                raise UpdateError(f'O download do llama.cpp falhou: {exc}') from exc
            if digest.hexdigest() != release['sha256']:
                raise UpdateError('O download não confere (SHA-256). Nada foi alterado.')
            progress('Extraindo…')
            _extract(archive, target)
        names = BUILDS[PLATFORM]
        executable, backend = _find(target, names['server']), _find(target, names['backend'])
        # Linux builds may link HIP into the server; only Windows always ships the backend DLL.
        if not executable or (not backend and PLATFORM == 'windows'):
            raise UpdateError(f"O pacote não tem {names['server']} e {names['backend']}. Nada foi alterado.")
        progress('Testando o novo llama-server…')
        _use(executable, backend, build)
        progress(f'llama.cpp b{build} instalado. Vale a partir da próxima mensagem.')
        return {'build': build, 'executable': str(executable), 'backend': str(backend or '')}
    except BaseException:
        if created and not _configured_inside(target):
            shutil.rmtree(target, ignore_errors=True)
        raise
    finally:
        archive.unlink(missing_ok=True)


def llamacpp_builds(runtime_root):
    builds = []
    for folder in Path(runtime_root).glob('llamacpp-rocm-b*'):
        match = FOLDER.match(folder.name)
        names = BUILDS[PLATFORM]
        executable, backend = _find(folder, names['server']), _find(folder, names['backend'])
        if match and executable and executable.is_file() and (backend or PLATFORM != 'windows'):
            builds.append({'build': int(match[1]), 'executable': str(executable), 'backend': str(backend or '')})
    return sorted(builds, key=lambda item: item['build'], reverse=True)


def llamacpp_rollback(build, runtime_root, progress):
    chosen = next((item for item in llamacpp_builds(runtime_root) if item['build'] == build), None)
    if chosen is None:
        raise UpdateError(f'O build {build} não está instalado.')
    progress(f'Voltando para o llama.cpp b{build}…')
    _use(chosen['executable'], chosen['backend'], build)
    progress(f'Usando o llama.cpp b{build}.')
    return chosen


def runtime_root(config=None):
    """Where builds live: beside the configured one, else %LOCALAPPDATA%/Verna/runtime
    (~/.local/share/verna/runtime on Linux)."""
    if config is None:
        from tools.llamacpp_backend.factory import configuration
        config = configuration()
    executable = config.get('executable')
    if executable:  # The server may sit in a subfolder of the build folder (build/bin on Linux).
        for parent in Path(executable).parents:
            if FOLDER.match(parent.name):
                return parent.parent
    if PLATFORM == 'windows':
        return Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'Verna/runtime'
    return Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share') / 'verna/runtime'


# --- Strata -------------------------------------------------------------------

def _version(value):
    return value.get('version') if isinstance(value, dict) else value


def strata_check(configured=None):
    from tools.strata_backend import cli
    payload = cli.run_json(['update', '--check'], 120, configured)
    return {part: {'installed': _version((payload.get(part) or {}).get('installed')),
                   'offered': _version((payload.get(part) or {}).get('offered')),
                   'status': (payload.get(part) or {}).get('status')}
            for part in ('engine', 'control')}


def _describe(event):
    text = event.get('message') or event.get('text') or event.get('line')
    if text:
        return str(text)
    stage, pct = event.get('stage') or event.get('step') or event.get('action'), event.get('pct')
    return ' '.join(str(part) for part in (stage, f'{pct}%' if pct is not None else None) if part) or 'Atualizando…'


def strata_install(progress, configured=None):
    from tools.strata_backend import cli
    from tools.strata_backend import factory
    try:
        result = cli.stream_jsonl(['update', '--yes', '--stop-model', '--start-again', '--output', 'jsonl'],
                                  1800, lambda event: progress(_describe(event)), configured)
    finally:
        factory._lifecycle.invalidate()  # A restarted engine may have a new address or key.
    return result


# --- background jobs ----------------------------------------------------------

def _settings_cli():
    from tools.inference_backend import load_config
    return load_config()['strata']['cli']


def _run_llamacpp(progress):
    release = llamacpp_latest()
    return llamacpp_install(release, runtime_root(), progress)


def _run_rollback(build, progress):
    return llamacpp_rollback(build, runtime_root(), progress)


def _run_strata(progress):
    return strata_install(progress, _settings_cli())


class UpdateJobs:
    """One update at a time, in the background; the page polls status()."""

    def __init__(self):
        self._lock = threading.Lock()
        self._status = {'kind': None, 'state': 'idle', 'lines': [], 'result': None, 'error': None}

    def status(self):
        with self._lock:
            return {**self._status, 'lines': list(self._status['lines'])}

    def _line(self, text):
        with self._lock:
            self._status['lines'] = (self._status['lines'] + [text])[-50:]

    def start(self, kind, busy):
        rollback = re.fullmatch(r'llamacpp-rollback:(\d+)', kind or '')
        if kind not in ('llamacpp', 'strata') and not rollback:
            return {'ok': False, 'error': f'Atualização desconhecida: {kind}'}
        if busy():
            return {'ok': False, 'error': 'Aguarde a geração terminar antes de atualizar.'}
        with self._lock:
            if self._status['state'] == 'running':
                return {'ok': False, 'error': 'Já existe uma atualização em andamento.'}
            self._status = {'kind': kind, 'state': 'running', 'lines': [], 'result': None, 'error': None}
        if rollback:
            work = lambda progress: _run_rollback(int(rollback[1]), progress)
        else:
            work = _run_strata if kind == 'strata' else _run_llamacpp
        threading.Thread(target=self._run, args=(work,), name='verna-update', daemon=True).start()
        return {'ok': True, 'kind': kind}

    def _run(self, work):
        try:
            result = work(self._line)
        except Exception as exc:  # Every failure is reported in Settings; nothing is switched.
            with self._lock:
                self._status.update(state='error', error=str(exc))
            return
        with self._lock:
            self._status.update(state='done', result=result)


JOBS = UpdateJobs()
