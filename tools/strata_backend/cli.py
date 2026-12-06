"""Run the Strata CLI with machine-readable output; never through a shell.

On Windows Strata's bundled Python is run directly (not through strata.cmd), so a
timeout or a cancel kills the real process; elsewhere each command runs in its own process
group and the whole group is killed. Output goes to files, not pipes: a process Strata
starts (the engine) may inherit the handles and live on, and must never keep Verna waiting.
"""
import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path


class StrataError(ValueError):
    """A Strata command failed; the message is safe to show in the UI.

    A ValueError, so chat reports it like any other model error (INFERENCE_ERRORS).
    """


_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
NOT_FOUND = ('Strata não encontrado. Instale o Strata ou informe o caminho do strata.cmd.' if os.name == 'nt' else
             'Strata não encontrado. Instale o Strata ou informe o executável strata: '
             'verna --setup --strata-cli PATH.')


def _spawn_options():
    """No console window on Windows; elsewhere a process group of its own, so _kill reaches
    whatever the launcher script started and a closed terminal does not hang it up."""
    return {'creationflags': _NO_WINDOW} if os.name == 'nt' else {'start_new_session': True}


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
    raise StrataError(NOT_FOUND)


def command(configured=None):
    """The argv prefix and environment for a Strata command."""
    launcher = locate(configured)
    env = {**os.environ, 'PYTHONUTF8': '1'}
    root = launcher.parent.parent
    python, script = root / 'python/python.exe', root / 'strata.py'
    if launcher.name.lower() == 'strata.cmd' and python.is_file() and script.is_file():
        # What strata.cmd does for its private runtime, without cmd.exe in between.
        env['PYTHONNOUSERSITE'] = '1'
        env.pop('PYTHONHOME', None)
        env.pop('PYTHONPATH', None)
        return [str(python), str(script)], env
    return [str(launcher)], env


def _kill(process):
    if os.name == 'nt':
        subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'], capture_output=True,
                       creationflags=_NO_WINDOW, timeout=15)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            process.kill()
    try:
        process.wait(5)
    except subprocess.TimeoutExpired:
        pass


def _execute(argv, env, timeout, check=None):
    """Run to completion; poll `check` (cancel) and the timeout instead of blocking on pipes."""
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            process = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=out, stderr=err, env=env,
                                       **_spawn_options())
        except OSError as exc:
            raise StrataError(f'Não foi possível executar o Strata: {exc}') from exc
        deadline = time.monotonic() + timeout
        try:
            while process.poll() is None:
                if check is not None:
                    check()
                if time.monotonic() > deadline:
                    raise StrataError(f'Strata não respondeu em {timeout:g}s.')
                time.sleep(.1)
        except BaseException:
            _kill(process)
            raise
        out.seek(0)
        err.seek(0)
        read = lambda file: file.read().decode('utf-8', errors='replace')
        return subprocess.CompletedProcess(argv, process.returncode, read(out), read(err))


def _run(args, timeout, configured, check=None):
    prefix, env = command(configured)
    return _execute([*prefix, *args], env, timeout, check)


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


def _error_text(payload):
    error = payload.get('error')
    if isinstance(error, dict):
        error = error.get('message') or error.get('code')
    return str(error or 'Strata recusou o comando.')


def _failure(result):
    tail = (result.stderr or result.stdout or '').strip().splitlines()[-3:]
    return StrataError('\n'.join(tail) or f'Strata terminou com o código {result.returncode}.')


def run_json(args, timeout, configured=None, check=None):
    result = _run([*args, '--output', 'json'], timeout, configured, check)
    payload = _last_json(result.stdout)
    if payload is None:
        raise _failure(result)
    if payload.get('ok') is False:
        raise StrataError(_error_text(payload))
    return payload


def run_text(args, timeout, configured=None, check=None):
    result = _run(list(args), timeout, configured, check)
    if result.returncode:
        raise _failure(result)
    return result.stdout


def presets(configured=None):
    return run_json(['launch', '--list-presets'], 30, configured).get('presets') or []


def running(configured=None, check=None):
    return run_json(['launch', '--status'], 30, configured, check).get('running') or []


def show_key(preset, configured=None, check=None):
    args = ['launch', '--show-key'] + (['--preset', preset] if preset else [])
    try:
        lines = [line.strip() for line in run_text(args, 30, configured, check).splitlines() if line.strip()]
    except StrataError:
        return None
    return lines[-1] if lines else None


def stop(preset, configured=None):
    """Stop a launch preset. `launch --stop` prints only text; success is the exit code."""
    run_text(['launch', '--stop', '--preset', preset], 200, configured)


def stream_jsonl(args, timeout, on_line, configured=None):
    """Run a long command that prints one JSON object per line; report each, return the last."""
    prefix, env = command(configured)
    try:
        process = subprocess.Popen([*prefix, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='replace',
                                   env=env, **_spawn_options())
    except OSError as exc:
        raise StrataError(f'Não foi possível executar o Strata: {exc}') from exc
    state = {'last': None}
    stderr = []

    def read_out():
        for line in process.stdout:
            payload = _last_json(line)
            if payload is not None:
                state['last'] = payload
                on_line(payload)

    readers = [threading.Thread(target=read_out, daemon=True),
               threading.Thread(target=lambda: stderr.extend(process.stderr), daemon=True)]
    for reader in readers:
        reader.start()
    try:
        code = process.wait(timeout)
    except subprocess.TimeoutExpired:
        _kill(process)
        raise StrataError(f'Strata não respondeu em {timeout:g}s.')
    for reader in readers:
        reader.join(2)  # An engine restarted by the update may hold the pipes; never wait on it.
    last = state['last']
    if last is not None and last.get('ok') is False:
        raise StrataError(_error_text(last))
    if code:
        tail = ''.join(stderr).strip().splitlines()[-3:]
        raise StrataError('\n'.join(tail) or f'Strata terminou com o código {code}.')
    return last or {}
