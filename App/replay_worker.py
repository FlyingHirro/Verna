"""Write-restricted worker for trusted local replays. Reads and inference networking remain available."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def isolated_process(argv, folder, timeout, *, request=None):
    """Restrict writes for both model tools and grading. Never fall back to a plain subprocess."""
    from tools.owned_process import owned_process
    folder = str(Path(folder).resolve())
    allowed = {'PATH', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT', 'HOME', 'USERPROFILE',
               'LANG', 'LC_ALL', 'VIRTUAL_ENV', 'LD_LIBRARY_PATH', 'APPDATA', 'LOCALAPPDATA'}
    if request is not None:
        allowed.update({'VERNA_INFERENCE_CONFIG', 'VERNA_LLAMACPP_CONFIG'})
    env = {k: v for k, v in os.environ.items() if k.upper() in allowed}
    env.update(PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1', VERNA_COMMAND_SANDBOX='0')
    with tempfile.TemporaryDirectory(prefix='verna-worker-') as data:
        if sys.platform == 'linux' and shutil.which('bwrap'):
            argv = [shutil.which('bwrap'), '--die-with-parent', '--unshare-pid', '--new-session',
                    '--ro-bind', '/', '/', '--dev', '/dev', '--proc', '/proc',
                    '--bind', folder, folder, '--bind', data, data, '--chdir', folder,
                    *(['--unshare-net'] if request is None else []), '--', *argv]
        elif os.name == 'nt':
            from tools.write_sandbox import replay_command
            argv = replay_command(argv, folder, data)
        else:
            raise RuntimeError('Replay needs Linux bubblewrap or the Windows write sandbox.')
        env.update(TMPDIR=data, TEMP=data, TMP=data, VERNA_DATA_DIR=data)
        with owned_process(argv, cwd=folder, env=env, text=True, encoding='utf-8', errors='replace',
                           stdin=subprocess.PIPE if request is not None else subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            out, err = proc.communicate(json.dumps(request) if request is not None else None, timeout=timeout)
        if proc.returncode and ('bwrap:' in err or request is not None or proc.returncode == 0xC0DE):
            raise RuntimeError('Isolated worker failed: ' + err[-1000:])
        return subprocess.CompletedProcess(argv, proc.returncode, out, err)


def run(case, folder, timeout):
    command = [sys.executable, '-I', '-B', str(Path(__file__).resolve())]
    proc = isolated_process(command, folder, timeout + 10,
                            request={'case': case, 'timeout': timeout})
    return json.loads(proc.stdout)


if __name__ == '__main__':
    import contextlib
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    with contextlib.redirect_stdout(sys.stderr):
        from App.night_shift import core_runner
        payload = json.load(sys.stdin)
        stats = core_runner(payload['case'], Path.cwd(), payload['timeout'])
    print(json.dumps(stats))
