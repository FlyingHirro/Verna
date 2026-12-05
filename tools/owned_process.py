"""Own command descendants through completion/cancellation.

Inside a sandboxed autonomous run (``tools.sandbox.scope``) the command starts as a
confined process instead; outside one there is no filesystem sandbox."""
import ctypes
import os
import signal
import subprocess
from contextlib import contextmanager


@contextmanager
def owned_process(command, **kwargs):
    from tools import sandbox
    box = sandbox.current()
    if box is not None:
        if kwargs.get('text') or kwargs.get('encoding'):
            raise ValueError('Sandboxed commands use binary pipes.')
        with sandbox.confined_process(command, box, **kwargs) as proc:
            yield proc
        return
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
            job.close()  # Also kills descendants after their parent has exited.
        elif os.name != 'nt':
            try:os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:pass
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)
