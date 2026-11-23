"""Run the Strata CLI with machine-readable output; never through a shell."""
import json
import os
import shutil
import subprocess
from pathlib import Path


class StrataError(RuntimeError):
    """A Strata command failed; the message is safe to show in the UI."""


_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def locate(configured=None):
    if configured and Path(configured).is_file():
        return Path(configured)
    local = os.environ.get('LOCALAPPDATA')
    if local:
        bundled = Path(local) / 'Programs/Strata/control/bin/strata.cmd'
        if bundled.is_file():
            return bundled
    found = shutil.which('strata')
    if found:
        return Path(found)
    raise StrataError('Strata não encontrado. Instale o Strata ou informe o caminho do strata.cmd.')


def _run(args, timeout, configured):
    command = [str(locate(configured)), *args]
    try:
        return subprocess.run(command, capture_output=True, text=True, encoding='utf-8', errors='replace',
                              timeout=timeout, env={**os.environ, 'PYTHONUTF8': '1'}, creationflags=_NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise StrataError(f'Strata não respondeu em {timeout:g}s.') from exc
    except OSError as exc:
        raise StrataError(f'Não foi possível executar o Strata: {exc}') from exc


def _last_json(text):
    for line in reversed((text or '').splitlines()):
        line = line.strip()
        if line.startswith('{'):
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict):
                return value
    return None


def _failure(result):
    tail = (result.stderr or result.stdout or '').strip().splitlines()[-3:]
    return StrataError('\n'.join(tail) or f'Strata terminou com o código {result.returncode}.')


def run_json(args, timeout, configured=None):
    result = _run([*args, '--output', 'json'], timeout, configured)
    payload = _last_json(result.stdout)
    if payload is None:
        raise _failure(result)
    if payload.get('ok') is False:
        error = payload.get('error')
        if isinstance(error, dict):
            error = error.get('message') or error.get('code')
        raise StrataError(str(error or 'Strata recusou o comando.'))
    return payload


def run_text(args, timeout, configured=None):
    result = _run(list(args), timeout, configured)
    if result.returncode:
        raise _failure(result)
    return result.stdout


def presets(configured=None):
    return run_json(['launch', '--list-presets'], 30, configured).get('presets') or []


def running(configured=None):
    return run_json(['launch', '--status'], 30, configured).get('running') or []


def show_key(preset, configured=None):
    args = ['launch', '--show-key'] + (['--preset', preset] if preset else [])
    try:
        lines = [line.strip() for line in run_text(args, 30, configured).splitlines() if line.strip()]
    except StrataError:
        return None
    return lines[-1] if lines else None


def stream_jsonl(args, timeout, on_line, configured=None):
    """Run a long command that prints one JSON object per line; report each, return the last."""
    import threading
    command = [str(locate(configured)), *args]
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                   encoding='utf-8', errors='replace', env={**os.environ, 'PYTHONUTF8': '1'},
                                   creationflags=_NO_WINDOW)
    except OSError as exc:
        raise StrataError(f'Não foi possível executar o Strata: {exc}') from exc
    timed_out = threading.Event()

    def expire():
        timed_out.set()
        process.kill()

    killer = threading.Timer(timeout, expire)
    killer.daemon = True
    killer.start()
    last, stderr = None, []
    errors = threading.Thread(target=lambda: stderr.extend(process.stderr), daemon=True)
    errors.start()
    try:
        for line in process.stdout:
            payload = _last_json(line)
            if payload is not None:
                last = payload
                on_line(payload)
        code = process.wait()
    finally:
        killer.cancel()
    errors.join(1)
    if timed_out.is_set():
        raise StrataError(f'Strata não respondeu em {timeout:g}s.')
    if last is not None and last.get('ok') is False:
        error = last.get('error')
        raise StrataError(str((error.get('message') if isinstance(error, dict) else error) or 'Strata recusou o comando.'))
    if code:
        tail = ''.join(stderr).strip().splitlines()[-3:]
        raise StrataError('\n'.join(tail) or f'Strata terminou com o código {code}.')
    return last or {}
