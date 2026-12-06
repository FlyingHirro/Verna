"""A command in a real terminal: Windows ConPTY with suspended, job-owned startup, or a
POSIX pseudo-terminal in its own session.

No terminal emulator is required: stdout carries the merged UTF-8 VT stream.
The session consumer drains it on a separate thread, including during close.
API contract: https://learn.microsoft.com/windows/console/creating-a-pseudoconsole-session
"""
import ctypes
from ctypes import wintypes as w
import os
import subprocess
import threading
from contextlib import contextmanager


class _Coord(ctypes.Structure):
    _fields_ = [('X', ctypes.c_short), ('Y', ctypes.c_short)]


class _StartupInfo(ctypes.Structure):
    _fields_ = [('cb', w.DWORD), ('lpReserved', w.LPWSTR), ('lpDesktop', w.LPWSTR),
                ('lpTitle', w.LPWSTR), ('dwX', w.DWORD), ('dwY', w.DWORD),
                ('dwXSize', w.DWORD), ('dwYSize', w.DWORD), ('dwXCountChars', w.DWORD),
                ('dwYCountChars', w.DWORD), ('dwFillAttribute', w.DWORD),
                ('dwFlags', w.DWORD), ('wShowWindow', w.WORD), ('cbReserved2', w.WORD),
                ('lpReserved2', ctypes.c_void_p), ('hStdInput', w.HANDLE),
                ('hStdOutput', w.HANDLE), ('hStdError', w.HANDLE)]


class _StartupInfoEx(ctypes.Structure):
    _fields_ = [('StartupInfo', _StartupInfo), ('lpAttributeList', ctypes.c_void_p)]


class _ProcessInfo(ctypes.Structure):
    _fields_ = [('hProcess', w.HANDLE), ('hThread', w.HANDLE),
                ('dwProcessId', w.DWORD), ('dwThreadId', w.DWORD)]


def _api():
    if os.name != 'nt':
        raise ValueError('tty=true currently requires Windows ConPTY.')
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    declarations = {
        'CreatePipe': ([ctypes.POINTER(w.HANDLE), ctypes.POINTER(w.HANDLE), ctypes.c_void_p, w.DWORD], w.BOOL),
        'CloseHandle': ([w.HANDLE], w.BOOL),
        'CreatePseudoConsole': ([_Coord, w.HANDLE, w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)], ctypes.c_long),
        'ResizePseudoConsole': ([w.HANDLE, _Coord], ctypes.c_long),
        'ClosePseudoConsole': ([w.HANDLE], None),
        'InitializeProcThreadAttributeList': ([ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.POINTER(ctypes.c_size_t)], w.BOOL),
        'UpdateProcThreadAttribute': ([ctypes.c_void_p, w.DWORD, ctypes.c_size_t, ctypes.c_void_p,
                                      ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p], w.BOOL),
        'DeleteProcThreadAttributeList': ([ctypes.c_void_p], None),
        'CreateProcessW': ([w.LPCWSTR, w.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, w.BOOL,
                            w.DWORD, ctypes.c_void_p, w.LPCWSTR, ctypes.POINTER(_StartupInfoEx),
                            ctypes.POINTER(_ProcessInfo)], w.BOOL),
        'ResumeThread': ([w.HANDLE], w.DWORD),
        'GetExitCodeProcess': ([w.HANDLE, ctypes.POINTER(w.DWORD)], w.BOOL),
        'WaitForSingleObject': ([w.HANDLE, w.DWORD], w.DWORD),
        'TerminateProcess': ([w.HANDLE, w.UINT], w.BOOL),
    }
    for name, (arguments, returns) in declarations.items():
        fn = getattr(k, name)
        fn.argtypes, fn.restype = arguments, returns
    return k


def _checked(value):
    if not value:
        raise ctypes.WinError(ctypes.get_last_error())
    return value


class TerminalProcess:
    def __init__(self, command, cwd, env, rows=30, cols=120):
        import msvcrt
        self.k = k = _api()
        self._terminal_lock = threading.RLock()
        self._handle = self.hpc = self.job = None
        self.stdin = self.stdout = self.stderr = None
        self.returncode = None
        self.rows, self.cols = rows, cols
        input_read, input_write, output_read, output_write = (w.HANDLE() for _ in range(4))
        handles = []
        attributes = None
        attributes_initialized = False
        pi = _ProcessInfo()
        try:
            _checked(k.CreatePipe(ctypes.byref(input_read), ctypes.byref(input_write), None, 0))
            handles.extend([input_read.value, input_write.value])
            _checked(k.CreatePipe(ctypes.byref(output_read), ctypes.byref(output_write), None, 0))
            handles.extend([output_read.value, output_write.value])
            hpc = w.HANDLE()
            hr = k.CreatePseudoConsole(_Coord(cols, rows), input_read, output_write, 0, ctypes.byref(hpc))
            if hr < 0:
                raise OSError(f'CreatePseudoConsole failed: HRESULT 0x{hr & 0xffffffff:08x}')
            self.hpc = hpc.value
            size = ctypes.c_size_t()
            k.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
            attributes = ctypes.create_string_buffer(size.value)
            _checked(k.InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(size)))
            attributes_initialized = True
            _checked(k.UpdateProcThreadAttribute(attributes, 0, 0x00020016,
                                                self.hpc, ctypes.sizeof(w.HANDLE), None, None))
            si = _StartupInfoEx()
            si.StartupInfo.cb = ctypes.sizeof(si)
            # Explicit null STARTF_USESTDHANDLES lets ConPTY initialize console
            # handles instead of inheriting the host's redirected pipe handles.
            si.StartupInfo.dwFlags = 0x100
            si.lpAttributeList = ctypes.cast(attributes, ctypes.c_void_p)
            environment = ctypes.create_unicode_buffer('\0'.join(
                f'{key}={value}' for key, value in sorted(env.items(), key=lambda item: item[0].casefold())) + '\0\0')
            line = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
            # EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT | CREATE_SUSPENDED.
            _checked(k.CreateProcessW(None, line, None, None, False, 0x80000 | 0x400 | 4,
                                      environment, cwd, ctypes.byref(si), ctypes.byref(pi)))
            self._handle, self.pid = pi.hProcess, pi.dwProcessId
            from tools.llamacpp_backend.runtime_supervisor import WindowsJob
            self.job = WindowsJob(self)
            self.stdin = os.fdopen(msvcrt.open_osfhandle(input_write.value, os.O_WRONLY | os.O_BINARY), 'wb', buffering=0)
            handles.remove(input_write.value)
            self.stdout = os.fdopen(msvcrt.open_osfhandle(output_read.value, os.O_RDONLY | os.O_BINARY), 'rb', buffering=0)
            handles.remove(output_read.value)
            if k.ResumeThread(pi.hThread) == 0xffffffff:
                raise ctypes.WinError(ctypes.get_last_error())
        except BaseException:
            for handle in handles:
                k.CloseHandle(handle)
            handles.clear()
            if self.stdout is not None:
                self.stdout.close()  # No independent reader exists on init failure.
            self.close()
            raise
        finally:
            if pi.hThread:
                k.CloseHandle(pi.hThread)
            if attributes_initialized:
                k.DeleteProcThreadAttributeList(attributes)
            for handle in handles:
                k.CloseHandle(handle)

    def poll(self):
        if self.returncode is None and self._handle:
            if self.k.WaitForSingleObject(self._handle, 0) == 0:
                code = w.DWORD()
                _checked(self.k.GetExitCodeProcess(self._handle, ctypes.byref(code)))
                self.returncode = code.value
        return self.returncode

    def wait(self, timeout=None):
        if self._handle and self.returncode is None:
            state = self.k.WaitForSingleObject(self._handle, 0xffffffff if timeout is None else int(timeout * 1000))
            if state == 0x102:
                raise subprocess.TimeoutExpired('terminal', timeout)
            if state != 0:
                raise ctypes.WinError(ctypes.get_last_error())
            self.poll()
        return self.returncode

    def kill(self):
        if self._handle and self.poll() is None:
            _checked(self.k.TerminateProcess(self._handle, 1))

    def resize(self, rows, cols):
        with self._terminal_lock:
            if not self.hpc:
                raise ValueError('Terminal has closed.')
            hr = self.k.ResizePseudoConsole(self.hpc, _Coord(cols, rows))
            if hr < 0:
                raise OSError(f'ResizePseudoConsole failed: HRESULT 0x{hr & 0xffffffff:08x}')
            self.rows, self.cols = rows, cols

    def close(self):
        owned = self.job is not None
        if self.job is not None:
            self.job.close()
            self.job = None
        if self._handle:
            if not owned and self.poll() is None:
                self.kill()
            self.wait(timeout=10)
        if self.stdin is not None and not self.stdin.closed:
            self.stdin.close()
        with self._terminal_lock:
            if self.hpc:
                # The independent reader remains active during close. Serialize
                # resize with handle disposal to avoid a stale native pointer.
                self.k.ClosePseudoConsole(self.hpc)
                self.hpc = None
        if self._handle:
            self.k.CloseHandle(self._handle)
            self._handle = None


class PosixTerminalProcess:
    """The same interface on a POSIX pty: stdout is the pty master, stderr goes there too.

    The command leads its own session (so close() stops what it started) but does not take
    the pty as its controlling terminal: isatty() is true for its standard streams, while a
    program that opens /dev/tty itself (a password prompt) does not find one.
    """

    def __init__(self, command, cwd, env, rows=30, cols=120):
        import pty
        self.rows, self.cols = rows, cols
        self.returncode = None
        self.stdin = self.stdout = self.stderr = None
        self._terminal_lock = threading.RLock()
        master, slave = pty.openpty()
        try:
            self._master = master
            self._size(rows, cols)
            env = {**env, 'TERM': env.get('TERM') or 'xterm-256color'}
            self._proc = subprocess.Popen(command, cwd=cwd, env=env, stdin=slave, stdout=slave, stderr=slave,
                                          start_new_session=True, close_fds=True)
        except BaseException:
            os.close(master)
            raise
        finally:
            os.close(slave)
        self.pid = self._proc.pid
        self.stdout = os.fdopen(master, 'rb', buffering=0)
        self.stdin = os.fdopen(os.dup(master), 'wb', buffering=0)

    def _size(self, rows, cols):
        import fcntl
        import struct
        import termios
        fcntl.ioctl(self._master, termios.TIOCSWINSZ, struct.pack('HHHH', rows, cols, 0, 0))

    def poll(self):
        self.returncode = self._proc.poll()
        return self.returncode

    def wait(self, timeout=None):
        self.returncode = self._proc.wait(timeout)
        return self.returncode

    def kill(self):
        import signal
        try:
            os.killpg(self.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass

    def resize(self, rows, cols):
        with self._terminal_lock:
            if self.stdout is None or self.stdout.closed:
                raise ValueError('Terminal has closed.')
            self._size(rows, cols)
            self.rows, self.cols = rows, cols

    def close(self):
        self.kill()  # Also what the command started, as a job object would on Windows.
        try:
            self.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        if self.stdin is not None and not self.stdin.closed:
            self.stdin.close()


@contextmanager
def terminal_process(command, cwd, env, rows=30, cols=120, **_kwargs):
    kind = TerminalProcess if os.name == 'nt' else PosixTerminalProcess
    process = kind(command, cwd, env, rows, cols)
    try:
        yield process
    finally:
        process.close()
