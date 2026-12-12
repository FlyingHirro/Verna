"""Own command descendants through completion/cancellation; no filesystem sandbox."""
import ctypes
import os
import signal
import subprocess
from contextlib import contextmanager


@contextmanager
def owned_process(command, **kwargs):
    job = None
    if os.name == 'nt':
        # Suspend before attachment so a fast child cannot escape ownership.
        kwargs['creationflags'] = kwargs.get('creationflags', 0) | subprocess.CREATE_NO_WINDOW | 4
    else:
        kwargs['start_new_session'] = True
    proc = subprocess.Popen(command, **kwargs)
    try:
        if os.name == 'nt':
            from tools.llamacpp_backend.runtime_supervisor import WindowsJob
            job = WindowsJob(proc)
            resume = ctypes.WinDLL('ntdll').NtResumeProcess
            resume.argtypes = [ctypes.c_void_p]
            resume.restype = ctypes.c_long
            if resume(int(proc._handle)) != 0:
                raise OSError('Cannot resume owned command')
        yield proc
    finally:
        if job is not None:
            # Closing the job starts asynchronous termination. Wait for the
            # descendants too before the caller tries to remove their working folder.
            import psutil
            try:
                descendants = psutil.Process(proc.pid).children(recursive=True)
            except psutil.Error:
                descendants = []
            job.close()
            if descendants:
                psutil.wait_procs(descendants, timeout=3)
        elif os.name != 'nt':
            try:os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:pass
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)
