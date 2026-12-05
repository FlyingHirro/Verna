"""Windows confinement for sandboxed commands: a Low integrity token inside a restricted Job Object.

A process at Low integrity cannot write to anything labelled Medium, which is every
ordinary user file, folder and registry key ("no write up"). The sandbox root is
labelled Low once (``icacls <root> /setintegritylevel (OI)(CI)L``) so confined code can
work there; temp files and tool caches go to ``%USERPROFILE%\\AppData\\LocalLow\\Verna``,
which Windows already labels Low. The token also drops every privilege
(``DISABLE_MAX_PRIVILEGE``).

The Job Object kills the whole process tree when the command ends and applies UI
restrictions: no use of other processes' windows, no clipboard, no system parameters or
display settings, no desktop switching, no shutdown. User Interface Privilege Isolation
already stops a Low process from sending input to normal windows.

Not covered: reading files the user can read, and network access.
Process creation follows the documented pattern in "Designing Applications to Run at a
Low Integrity Level" (CreateRestrictedToken, SetTokenInformation(TokenIntegrityLevel),
CreateProcessAsUserW), with PROC_THREAD_ATTRIBUTE_HANDLE_LIST so the child inherits
only its three pipe ends.
"""
import ctypes
import os
import shutil
import subprocess
import threading
from contextlib import contextmanager
from ctypes import wintypes as w
from pathlib import Path

LOW_INTEGRITY_SID = 'S-1-16-4096'
# JOB_OBJECT_UILIMIT_HANDLES | READCLIPBOARD | WRITECLIPBOARD | SYSTEMPARAMETERS |
# DISPLAYSETTINGS | GLOBALATOMS | DESKTOP | EXITWINDOWS.
UI_RESTRICTIONS = 0xFF
_TOKEN_ACCESS = 0x0001 | 0x0002 | 0x0008 | 0x0080  # ASSIGN_PRIMARY | DUPLICATE | QUERY | ADJUST_DEFAULT
_DISABLE_MAX_PRIVILEGE = 0x1
_SE_GROUP_INTEGRITY = 0x20
_TOKEN_INTEGRITY_LEVEL = 25
_HANDLE_FLAG_INHERIT = 0x1
_PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
_STARTF_USESTDHANDLES = 0x100
# EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT | CREATE_SUSPENDED | CREATE_NO_WINDOW.
_CREATE_FLAGS = 0x80000 | 0x400 | 0x4 | 0x08000000

_probe_lock = threading.Lock()
_probe_result = []  # [reason or None] once probed
_labelled = set()


class _SidAndAttributes(ctypes.Structure):
    _fields_ = [('Sid', ctypes.c_void_p), ('Attributes', w.DWORD)]


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [('nLength', w.DWORD), ('lpSecurityDescriptor', ctypes.c_void_p), ('bInheritHandle', w.BOOL)]


def _apis():
    from tools.terminal_process import _api, _ProcessInfo, _StartupInfoEx
    k = _api()
    k.GetCurrentProcess.argtypes, k.GetCurrentProcess.restype = [], w.HANDLE
    k.LocalFree.argtypes, k.LocalFree.restype = [ctypes.c_void_p], ctypes.c_void_p
    k.SetHandleInformation.argtypes, k.SetHandleInformation.restype = [w.HANDLE, w.DWORD, w.DWORD], w.BOOL
    a = ctypes.WinDLL('advapi32', use_last_error=True)
    declarations = {
        'OpenProcessToken': ([w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)], w.BOOL),
        'CreateRestrictedToken': ([w.HANDLE, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, ctypes.c_void_p,
                                   w.DWORD, ctypes.c_void_p, ctypes.POINTER(w.HANDLE)], w.BOOL),
        'ConvertStringSidToSidW': ([w.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)], w.BOOL),
        'GetLengthSid': ([ctypes.c_void_p], w.DWORD),
        'SetTokenInformation': ([w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD], w.BOOL),
        'CreateProcessAsUserW': ([w.HANDLE, w.LPCWSTR, w.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, w.BOOL,
                                  w.DWORD, ctypes.c_void_p, w.LPCWSTR, ctypes.POINTER(_StartupInfoEx),
                                  ctypes.POINTER(_ProcessInfo)], w.BOOL),
    }
    for name, (arguments, returns) in declarations.items():
        fn = getattr(a, name)
        fn.argtypes, fn.restype = arguments, returns
    return k, a


def _ok(value):
    if not value:
        raise ctypes.WinError(ctypes.get_last_error())
    return value


def low_folder():
    """%USERPROFILE%\\AppData\\LocalLow\\Verna: Windows labels LocalLow Low already."""
    return Path(os.environ.get('USERPROFILE') or Path.home()) / 'AppData' / 'LocalLow' / 'Verna'


def work_folders():
    """(temp, cache) folders a confined process may write to."""
    temp, cache = low_folder() / 'temp', low_folder() / 'cache'
    temp.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    return str(temp), str(cache)


def low_token():
    """A primary token for this user with no privileges at Low integrity. The caller closes it."""
    k, a = _apis()
    process_token, token, sid = w.HANDLE(), w.HANDLE(), ctypes.c_void_p()
    _ok(a.OpenProcessToken(k.GetCurrentProcess(), _TOKEN_ACCESS, ctypes.byref(process_token)))
    try:
        _ok(a.CreateRestrictedToken(process_token, _DISABLE_MAX_PRIVILEGE, 0, None, 0, None, 0, None,
                                    ctypes.byref(token)))
        _ok(a.ConvertStringSidToSidW(LOW_INTEGRITY_SID, ctypes.byref(sid)))
        label = _SidAndAttributes(sid.value, _SE_GROUP_INTEGRITY)  # TOKEN_MANDATORY_LABEL
        _ok(a.SetTokenInformation(token, _TOKEN_INTEGRITY_LEVEL, ctypes.byref(label),
                                  ctypes.sizeof(label) + a.GetLengthSid(sid)))
    except BaseException:
        if token.value:
            k.CloseHandle(token)
        raise
    finally:
        if sid.value:
            k.LocalFree(sid)
        k.CloseHandle(process_token)
    return token.value


def unavailable_reason():
    """Why confined processes cannot start here, or None. Probed once per process."""
    if os.name != 'nt':
        return 'confined commands need Windows'
    with _probe_lock:
        if not _probe_result:
            reason = None
            if shutil.which('icacls') is None:
                reason = 'icacls was not found'
            else:
                try:
                    k, _ = _apis()
                    k.CloseHandle(low_token())
                    work_folders()
                except OSError as exc:
                    reason = f'cannot create a Low integrity token ({exc})'
            _probe_result.append(reason)
        return _probe_result[0]


def _store_labelled():
    try:
        from tools import workspace_store
        return set((workspace_store.get('setting', 'sandbox') or {}).get('labelled', []))
    except Exception:
        return set()


def _remember_labelled(root):
    try:
        from tools import workspace_store
        saved = workspace_store.get('setting', 'sandbox') or {}
        labelled = sorted(set(saved.get('labelled', [])) | {root})
        workspace_store.save('setting', {**saved, 'labelled': labelled}, 'sandbox')
    except Exception as exc:  # Labelling again next time is harmless.
        print(f'[sandbox] Cannot record labelled folder: {exc}')


def prepare_root(root):
    """Label ``root`` Low (inherited by everything under it) so confined code can write there."""
    from tools.sandbox import SandboxUnavailable
    root = os.path.normcase(os.path.realpath(root))
    low = os.path.normcase(os.path.realpath(low_folder()))
    if root in _labelled or os.path.commonpath([root, low]) == low:
        return
    if root in _store_labelled() and os.path.isdir(root):
        _labelled.add(root)
        return
    try:
        done = subprocess.run(['icacls', root, '/setintegritylevel', '(OI)(CI)L', '/Q'], capture_output=True,
                              text=True, timeout=600, creationflags=0x08000000, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SandboxUnavailable(f'Sandbox unavailable: cannot label {root} for confined writes ({exc}).')
    if done.returncode != 0:
        detail = (done.stderr or done.stdout or '').strip()[:300]
        raise SandboxUnavailable(f'Sandbox unavailable: icacls could not label {root} for confined writes '
                                 f'(exit {done.returncode}: {detail}).')
    _labelled.add(root)
    _remember_labelled(root)


def _environment_block(env):
    return ctypes.create_unicode_buffer('\0'.join(
        f'{key}={value}' for key, value in sorted(env.items(), key=lambda item: item[0].casefold())) + '\0\0')


class ConfinedProcess:
    """What process_session needs of a Popen: pipes, poll, wait, kill, returncode."""

    def __init__(self, command, cwd, env):
        import msvcrt

        from tools.llamacpp_backend.runtime_supervisor import WindowsJob
        from tools.terminal_process import _ProcessInfo, _StartupInfoEx
        k, a = _apis()
        self.k = k
        self._handle = self.job = self.pid = self.returncode = None
        self.stdin = self.stdout = self.stderr = None
        inherit = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), None, True)
        pipes = [(w.HANDLE(), w.HANDLE()) for _ in range(3)]  # (read end, write end)
        opened = []
        attributes, initialized, token = None, False, None
        pi = _ProcessInfo()
        try:
            for read, write in pipes:
                _ok(k.CreatePipe(ctypes.byref(read), ctypes.byref(write), ctypes.byref(inherit), 0))
                opened += [read.value, write.value]
            (in_read, in_write), (out_read, out_write), (err_read, err_write) = pipes
            for parent_end in (in_write, out_read, err_read):
                _ok(k.SetHandleInformation(parent_end, _HANDLE_FLAG_INHERIT, 0))
            child_ends = (w.HANDLE * 3)(in_read.value, out_write.value, err_write.value)
            size = ctypes.c_size_t()
            k.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
            attributes = ctypes.create_string_buffer(size.value)
            _ok(k.InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(size)))
            initialized = True
            _ok(k.UpdateProcThreadAttribute(attributes, 0, _PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                            ctypes.byref(child_ends), ctypes.sizeof(child_ends), None, None))
            si = _StartupInfoEx()
            si.StartupInfo.cb = ctypes.sizeof(si)
            si.StartupInfo.dwFlags = _STARTF_USESTDHANDLES
            si.StartupInfo.hStdInput = in_read.value
            si.StartupInfo.hStdOutput = out_write.value
            si.StartupInfo.hStdError = err_write.value
            si.lpAttributeList = ctypes.cast(attributes, ctypes.c_void_p)
            token = low_token()
            line = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
            _ok(a.CreateProcessAsUserW(token, None, line, None, None, True, _CREATE_FLAGS,
                                       _environment_block(env), cwd, ctypes.byref(si), ctypes.byref(pi)))
            self._handle, self.pid = pi.hProcess, pi.dwProcessId
            self.job = WindowsJob(self, ui_restrictions=UI_RESTRICTIONS)  # Before it runs a single instruction.
            for name, handle, mode, flags in (('stdin', in_write, 'wb', os.O_WRONLY),
                                              ('stdout', out_read, 'rb', os.O_RDONLY),
                                              ('stderr', err_read, 'rb', os.O_RDONLY)):
                setattr(self, name, os.fdopen(msvcrt.open_osfhandle(handle.value, flags | os.O_BINARY), mode,
                                              buffering=0))
                opened.remove(handle.value)
            if k.ResumeThread(pi.hThread) == 0xFFFFFFFF:
                raise ctypes.WinError(ctypes.get_last_error())
        except BaseException:
            for stream in (self.stdout, self.stderr):
                if stream is not None:
                    stream.close()  # No reader exists yet.
            self.close()
            raise
        finally:
            if pi.hThread:
                k.CloseHandle(pi.hThread)
            if initialized:
                k.DeleteProcThreadAttributeList(attributes)
            if token:
                k.CloseHandle(token)
            for handle in opened:  # The child's ends, which the parent must not keep open.
                k.CloseHandle(handle)

    def poll(self):
        if self.returncode is None and self._handle:
            if self.k.WaitForSingleObject(self._handle, 0) == 0:
                code = w.DWORD()
                _ok(self.k.GetExitCodeProcess(self._handle, ctypes.byref(code)))
                self.returncode = code.value
        return self.returncode

    def wait(self, timeout=None):
        if self._handle and self.returncode is None:
            state = self.k.WaitForSingleObject(self._handle, 0xFFFFFFFF if timeout is None else int(timeout * 1000))
            if state == 0x102:
                raise subprocess.TimeoutExpired('confined command', timeout)
            if state != 0:
                raise ctypes.WinError(ctypes.get_last_error())
            self.poll()
        return self.returncode

    def kill(self):
        if self._handle and self.poll() is None:
            _ok(self.k.TerminateProcess(self._handle, 1))

    def close(self):
        if self.job is not None:
            self.job.close()  # KILL_ON_JOB_CLOSE ends the whole tree.
            self.job = None
        if self._handle:
            if self.poll() is None:
                self.kill()
            self.wait(timeout=10)
        if self.stdin is not None and not self.stdin.closed:
            self.stdin.close()
        if self._handle:
            self.k.CloseHandle(self._handle)
            self._handle = None


@contextmanager
def confined_process(command, cwd, env):
    process = ConfinedProcess(command, cwd, env)
    try:
        yield process
    finally:
        process.close()
