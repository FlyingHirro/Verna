"""Keep the computer from sleeping while Verna works on a turn.

To suspend, the GPU driver first copies all of VRAM into RAM. With a local model
loaded RAM is already full, so an idle suspend mid-turn fails ("Cannot allocate
memory") after pausing GPU work for 20-30 s. On 2026-12-11 the third such try was
followed by an amdgpu firmware (MES) hang that only a reboot cleared.

Linux: hold a logind sleep inhibitor in 'block' mode, which makes logind refuse
Suspend outright ('block-weak' would let the same user's desktop override it).
systemd-inhibit runs `cat` on a pipe only this process writes to, so the lock ends
when the pipe closes: on release, or when Verna dies. Elsewhere this does nothing.
"""
import os
import shutil
import subprocess
import threading
from contextlib import contextmanager

_lock = threading.Lock()
_holders = 0
_process = None


def _start():
    executable = shutil.which('systemd-inhibit')
    if os.name == 'nt' or executable is None or not os.path.isdir('/run/systemd/system'):
        return None
    try:
        return subprocess.Popen(
            [executable, '--what=sleep', '--mode=block', '--who=Verna',
             '--why=Verna is working on a task', 'cat'],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
    except Exception as exc:  # Best effort: never let this break a turn.
        print(f'[sleep inhibit] could not block sleep: {type(exc).__name__}: {exc}')
        return None


def _stop(process):
    try:
        process.stdin.close()  # cat reads end of input, exits, and the lock goes with it.
        process.wait(timeout=5)
    except Exception:
        process.kill()


@contextmanager
def keep_awake():
    """Block system sleep while the block runs. Nested and concurrent turns share one lock."""
    global _holders, _process
    with _lock:
        _holders += 1
        if _holders == 1:
            _process = _start()
    try:
        yield
    finally:
        with _lock:
            _holders -= 1
            process, _process = (_process, None) if _holders == 0 else (None, _process)
        if process is not None:
            _stop(process)
