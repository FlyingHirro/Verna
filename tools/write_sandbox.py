"""Optional write containment for commands on Windows: a write-restricted token.

Off by default. When on, every run_command / execute_code / run_tests process starts through
this file as a small launcher. The launcher builds a restricted copy of Verna's own token
(DISABLE_MAX_PRIVILEGE | LUA_TOKEN | WRITE_RESTRICTED) whose restricting SIDs are a capability
SID per writable folder, the logon SID and Everyone, and starts the command with it. Windows
then grants a write only if the folder's ACL also allows one of those SIDs. Each writable folder
gets its own random capability SID, granted on that folder once with icacls, so a command in
one project cannot write another project granted earlier. This is the technique the Codex CLI
uses for its unelevated Windows sandbox.

Writable: the command's working folder (normally the project), a private temp folder (TEMP and
TMP point there) and any ``extra_write_roots``. Not contained: reads, the network, the
clipboard and desktop, and places whose ACL lets Everyone write. A working folder that is a
drive root, the home folder or one of its ancestors, or a system folder is refused.

Fail closed: before the first contained command (and again after a Windows or Python update)
a self-test proves on this machine that a write outside a granted folder is denied and one
inside is allowed. If that cannot be proven, commands are refused, never run uncontained.

  python -m tools.write_sandbox status | check | on | off | allow <folder> | disallow <folder>

The launcher part runs as ``python -I write_sandbox.py launch ...``: standard library only, so a
project file cannot shadow an import.
"""
import json
import os
import subprocess
import sys

SETTING_ID = 'command_sandbox'
ENV_OVERRIDE = 'VERNA_COMMAND_SANDBOX'
LAUNCH = 'launch'
LAUNCHER_FAILED = 0xC0DE  # exit code when the launcher itself could not start the command
SELF_TEST_TIMEOUT = 60


class SandboxError(PermissionError):
    """The command cannot run contained; it must not run at all (a 'blocked' result)."""


# --------------------------------------------------------------------------- launcher (stdlib only)

def _restricted_launch(sids, command_line):
    """Start ``command_line`` with a write-restricted token; return its exit code."""
    import ctypes
    from ctypes import wintypes as w

    advapi = ctypes.WinDLL('advapi32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)

    def check(ok, what):
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error(), what)

    class SID_AND_ATTRIBUTES(ctypes.Structure):
        _fields_ = [('Sid', ctypes.c_void_p), ('Attributes', w.DWORD)]

    class STARTUPINFOW(ctypes.Structure):
        _fields_ = [('cb', w.DWORD), ('lpReserved', w.LPWSTR), ('lpDesktop', w.LPWSTR), ('lpTitle', w.LPWSTR),
                    ('dwX', w.DWORD), ('dwY', w.DWORD), ('dwXSize', w.DWORD), ('dwYSize', w.DWORD),
                    ('dwXCountChars', w.DWORD), ('dwYCountChars', w.DWORD), ('dwFillAttribute', w.DWORD),
                    ('dwFlags', w.DWORD), ('wShowWindow', w.WORD), ('cbReserved2', w.WORD),
                    ('lpReserved2', ctypes.c_void_p), ('hStdInput', w.HANDLE), ('hStdOutput', w.HANDLE),
                    ('hStdError', w.HANDLE)]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [('hProcess', w.HANDLE), ('hThread', w.HANDLE), ('dwProcessId', w.DWORD),
                    ('dwThreadId', w.DWORD)]

    advapi.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
    advapi.GetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD,
                                           ctypes.POINTER(w.DWORD)]
    advapi.SetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    advapi.ConvertStringSidToSidW.argtypes = [w.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    advapi.GetLengthSid.argtypes = [ctypes.c_void_p]
    advapi.GetLengthSid.restype = w.DWORD
    advapi.CreateRestrictedToken.argtypes = [w.HANDLE, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD,
                                             ctypes.c_void_p, w.DWORD, ctypes.c_void_p,
                                             ctypes.POINTER(w.HANDLE)]
    advapi.InitializeAcl.argtypes = [ctypes.c_void_p, w.DWORD, w.DWORD]
    advapi.AddAccessAllowedAce.argtypes = [ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.c_void_p]
    advapi.CreateProcessAsUserW.argtypes = [w.HANDLE, w.LPCWSTR, w.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
                                            w.BOOL, w.DWORD, ctypes.c_void_p, w.LPCWSTR,
                                            ctypes.POINTER(STARTUPINFOW), ctypes.POINTER(PROCESS_INFORMATION)]
    kernel.GetCurrentProcess.restype = w.HANDLE
    kernel.GetStdHandle.restype = w.HANDLE
    kernel.GetStdHandle.argtypes = [w.DWORD]
    kernel.SetHandleInformation.argtypes = [w.HANDLE, w.DWORD, w.DWORD]
    kernel.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    kernel.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
    kernel.CloseHandle.argtypes = [w.HANDLE]

    TOKEN_ALL_ACCESS, TOKEN_GROUPS, TOKEN_DEFAULT_DACL = 0xF01FF, 2, 6
    DISABLE_MAX_PRIVILEGE, LUA_TOKEN, WRITE_RESTRICTED = 0x1, 0x4, 0x8
    SE_GROUP_LOGON_ID = 0xC0000000
    ACL_REVISION, GENERIC_ALL, READ_CONTROL = 2, 0x10000000, 0x00020000
    STARTF_USESTDHANDLES, HANDLE_FLAG_INHERIT = 0x100, 0x1
    CREATE_NO_WINDOW, INFINITE = 0x08000000, 0xFFFFFFFF

    token = w.HANDLE()
    check(advapi.OpenProcessToken(kernel.GetCurrentProcess(), TOKEN_ALL_ACCESS, ctypes.byref(token)),
          'OpenProcessToken')

    # The logon SID: restricting SID (pipes and the desktop keep working) and default-DACL owner.
    size = w.DWORD()
    advapi.GetTokenInformation(token, TOKEN_GROUPS, None, 0, ctypes.byref(size))
    groups = ctypes.create_string_buffer(size.value)
    check(advapi.GetTokenInformation(token, TOKEN_GROUPS, groups, size, ctypes.byref(size)), 'GetTokenInformation')
    count = ctypes.cast(groups, ctypes.POINTER(w.DWORD))[0]
    entries = ctypes.cast(ctypes.addressof(groups) + ctypes.sizeof(ctypes.c_void_p),
                          ctypes.POINTER(SID_AND_ATTRIBUTES))
    logon = next((entries[i].Sid for i in range(count)
                  if entries[i].Attributes & SE_GROUP_LOGON_ID == SE_GROUP_LOGON_ID), None)
    if not logon:
        raise OSError('this process has no logon SID')

    def sid(text):
        value = ctypes.c_void_p()
        check(advapi.ConvertStringSidToSidW(text, ctypes.byref(value)), 'ConvertStringSidToSidW ' + text)
        return value

    restricting = [sid(text).value for text in sids] + [logon, sid('S-1-1-0').value]  # caps, logon, Everyone
    array = (SID_AND_ATTRIBUTES * len(restricting))(*[SID_AND_ATTRIBUTES(s, 0) for s in restricting])
    restricted = w.HANDLE()
    check(advapi.CreateRestrictedToken(token, DISABLE_MAX_PRIVILEGE | LUA_TOKEN | WRITE_RESTRICTED, 0, None, 0,
                                       None, len(restricting), array, ctypes.byref(restricted)),
          'CreateRestrictedToken')

    # Default DACL for objects the command creates without an inherited ACL (pipes, events):
    # the logon SID may do anything; OWNER RIGHTS only READ_CONTROL. The same as Codex.
    owner_rights = sid('S-1-3-4')
    acl = ctypes.create_string_buffer(1024)
    check(advapi.InitializeAcl(acl, len(acl), ACL_REVISION), 'InitializeAcl')
    check(advapi.AddAccessAllowedAce(acl, ACL_REVISION, GENERIC_ALL, logon), 'AddAccessAllowedAce')
    check(advapi.AddAccessAllowedAce(acl, ACL_REVISION, READ_CONTROL, owner_rights), 'AddAccessAllowedAce')
    default_dacl = ctypes.c_void_p(ctypes.addressof(acl))
    check(advapi.SetTokenInformation(restricted, TOKEN_DEFAULT_DACL, ctypes.byref(default_dacl),
                                     ctypes.sizeof(default_dacl)), 'SetTokenInformation')

    info = STARTUPINFOW()
    info.cb = ctypes.sizeof(info)
    info.dwFlags = STARTF_USESTDHANDLES
    handles = [kernel.GetStdHandle(code) for code in (-10 & 0xFFFFFFFF, -11 & 0xFFFFFFFF, -12 & 0xFFFFFFFF)]
    for handle in handles:
        if handle and handle != w.HANDLE(-1).value:
            kernel.SetHandleInformation(handle, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT)
    info.hStdInput, info.hStdOutput, info.hStdError = handles
    # A launcher without a console (the usual case) gives the command a hidden one; under a
    # pseudo console (tty=true) the command shares it.
    flags = CREATE_NO_WINDOW if kernel.GetConsoleCP() == 0 else 0
    process = PROCESS_INFORMATION()
    buffer = ctypes.create_unicode_buffer(command_line)
    # Same environment and folder as this launcher; it already inherited Verna's job object.
    check(advapi.CreateProcessAsUserW(restricted, None, buffer, None, None, True, flags, None, None,
                                      ctypes.byref(info), ctypes.byref(process)), 'CreateProcessAsUserW')
    kernel.CloseHandle(process.hThread)
    kernel.WaitForSingleObject(process.hProcess, INFINITE)
    code = w.DWORD()
    check(kernel.GetExitCodeProcess(process.hProcess, ctypes.byref(code)), 'GetExitCodeProcess')
    return code.value


def parse_launch(argv):
    """['--sid', S, ..., '--', program, args...] -> ([S, ...], [program, args...])."""
    sids, rest = [], list(argv)
    while rest and rest[0] == '--sid' and len(rest) > 1:
        sids.append(rest[1])
        rest = rest[2:]
    if not rest or rest[0] != '--' or len(rest) < 2 or not sids:
        raise ValueError('usage: launch --sid S [--sid S ...] -- program [args...]')
    return sids, rest[1:]


def _launcher_main(argv):
    try:
        sids, command = parse_launch(argv)
        code = _restricted_launch(sids, subprocess.list2cmdline(command))
    except (OSError, ValueError) as exc:
        sys.stderr.write(f'[sandbox] could not start the command contained: {exc}\n')
        sys.stderr.flush()
        code = LAUNCHER_FAILED
    sys.stdout.flush()
    sys.stderr.flush()
    import ctypes
    ctypes.WinDLL('kernel32').ExitProcess(code)  # the full 32-bit code, e.g. 0xC0000005


# --------------------------------------------------------------------------- inside Verna

def _store():
    from tools import workspace_store
    return workspace_store


def settings():
    try:
        saved = _store().get('setting', SETTING_ID) or {}
    except Exception:
        saved = {}
    extra = saved.get('extra_write_roots') if isinstance(saved.get('extra_write_roots'), list) else []
    return {'enabled': saved.get('enabled') is True, 'extra_write_roots': [str(r) for r in extra if r]}


def save_settings(**values):
    data = {**settings(), **values}
    _store().save('setting', data, SETTING_ID)
    return data


def on_windows():
    return os.name == 'nt'


def enabled():
    override = os.environ.get(ENV_OVERRIDE, '').strip().lower()
    if override in ('1', 'true', 'on'):
        return True
    if override in ('0', 'false', 'off'):
        return False
    return settings()['enabled']


def _state_dir():
    from tools.toolkit_support import DATA_DIR
    return os.path.join(str(DATA_DIR), 'sandbox')


def _state_path():
    return os.path.join(_state_dir(), 'state.json')


def _load_state():
    try:
        with open(_state_path(), encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_state(state):
    os.makedirs(_state_dir(), exist_ok=True)
    temp = _state_path() + '.tmp'
    with open(temp, 'w', encoding='utf-8') as f:
        json.dump(state, f, indent=2)
    os.replace(temp, _state_path())


def _key(path):
    return os.path.normcase(os.path.realpath(path))


def new_sid():
    """A random SID in the form Windows uses for domain accounts; it names nobody."""
    import secrets
    return 'S-1-5-21-' + '-'.join(str(secrets.randbits(32)) for _ in range(4))


def machine_key():
    import platform
    return f'{platform.platform()}|{sys.version.split()[0]}|{sys.executable}'


def _refusal(root):
    """Why ``root`` may not be made writable, or None."""
    real = _key(root)
    parent = os.path.dirname(real)
    if parent == real:
        return 'a drive root'
    home = _key(os.path.expanduser('~'))
    if real == home or home.startswith(real.rstrip('\\/') + os.sep):
        return 'the home folder or one of its parents'
    for name in ('SystemRoot', 'ProgramFiles', 'ProgramFiles(x86)', 'ProgramData'):
        system = os.environ.get(name)
        if system and (real == _key(system) or real.startswith(_key(system).rstrip('\\/') + os.sep)):
            return 'a system folder'
    state = _key(_state_dir())
    if state == real or state.startswith(real.rstrip('\\/') + os.sep) or real.startswith(state + os.sep):
        return "the sandbox's own folder"
    return None


def _icacls_grant(root, sid):
    """Let ``sid`` modify ``root`` and everything under it (inherited by new files)."""
    argv = ['icacls', root, '/grant', f'*{sid}:(OI)(CI)M', '/C', '/Q']  # children inherit it
    done = subprocess.run(argv, capture_output=True, text=True, errors='replace', timeout=600,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if done.returncode != 0:
        raise SandboxError(f'icacls could not grant {root}: {(done.stderr or done.stdout).strip()[:300]}')


def _grant(state, root):
    """The capability SID of ``root``, granting it on first use."""
    roots = state.setdefault('roots', {})
    key = _key(root)
    entry = roots.get(key)
    if not entry:
        entry = roots[key] = {'sid': new_sid(), 'granted': False}
    if not entry.get('granted'):
        _icacls_grant(root, entry['sid'])
        entry['granted'] = True
        _save_state(state)
    return entry['sid']


def _granted_ancestor(state, folder):
    """The outermost already granted folder containing ``folder`` (its subtree is writable already)."""
    key = _key(folder)
    found = [root for root, entry in (state.get('roots') or {}).items() if entry.get('granted')
             and (key == root or key.startswith(root.rstrip('\\/') + os.sep)) and not _refusal(root)]
    return min(found, key=len) if found else None


def _temp_for(root):
    import hashlib
    return os.path.join(_state_dir(), 'temp', hashlib.sha256(_key(root).encode('utf-8')).hexdigest()[:16])


def launcher_argv(sids, argv):
    return [sys.executable, '-I', os.path.abspath(__file__), LAUNCH,
            *[part for s in sids for part in ('--sid', s)], '--', *argv]


def self_test(force=False):
    """(passed, detail): prove on this machine that the launcher contains writes."""
    if not on_windows():
        return False, 'the command sandbox works only on Windows'
    state = _load_state()
    previous = state.get('self_test') or {}
    if not force and previous.get('key') == machine_key() and previous.get('passed'):
        return True, 'passed earlier on this machine'
    import shutil
    import uuid
    probe = os.path.join(_state_dir(), 'probe-' + uuid.uuid4().hex[:12])
    inside, outside = os.path.join(probe, 'inside'), os.path.join(probe, 'outside')
    try:
        os.makedirs(inside)
        os.makedirs(outside)
        sid = new_sid()
        _icacls_grant(inside, sid)
        script = ('import json,os,sys\nr={}\nfor n,d in (("inside",sys.argv[1]),("outside",sys.argv[2])):\n'
                  ' try:\n  open(os.path.join(d,"w.txt"),"w").write("x");r[n]=True\n'
                  ' except OSError:\n  r[n]=False\nprint(json.dumps(r))')
        done = subprocess.run(launcher_argv([sid], [sys.executable, '-I', '-c', script, inside, outside]),
                              capture_output=True, text=True, errors='replace', timeout=SELF_TEST_TIMEOUT,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            seen = json.loads(done.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            seen = {}
        wrote_outside = os.path.exists(os.path.join(outside, 'w.txt'))
        passed = (done.returncode == 0 and seen.get('inside') is True and seen.get('outside') is False
                  and not wrote_outside)
        detail = ('a write outside the granted folder was denied and one inside was allowed' if passed else
                  f'exit code {done.returncode}, writes seen {seen or "none"}, '
                  f'outside file exists: {wrote_outside}; stderr: {done.stderr.strip()[:300]}')
    except (OSError, subprocess.SubprocessError) as exc:
        passed, detail = False, f'{type(exc).__name__}: {exc}'
    finally:
        shutil.rmtree(probe, ignore_errors=True)
    state = _load_state()
    state['self_test'] = {'key': machine_key(), 'passed': passed, 'detail': detail}
    try:
        _save_state(state)
    except OSError:
        pass
    return passed, detail


def replay_command(argv, folder, temporary):
    """Only the two disposable roots, independent of interactive extra grants."""
    passed, detail = self_test()
    if not passed:
        raise SandboxError(detail)
    sids = []
    for root in (folder, temporary):
        if _refusal(root):
            raise SandboxError('Unsafe replay root')
        sid = new_sid()
        _icacls_grant(root, sid)
        sids.append(sid)
    return launcher_argv(sids, argv)


def wrap(argv, cwd, env):
    """(argv, env, note) for a contained command; unchanged when the sandbox is off.

    Raises SandboxError when the sandbox is on but cannot contain this command: the caller must
    then not run it.
    """
    if not enabled():
        return list(argv), env, None
    if not on_windows():
        raise SandboxError('The command sandbox is on, but it works only on Windows; turn it off with '
                           '`python -m tools.write_sandbox off` to run commands here.')
    passed, detail = self_test()
    if not passed:
        raise SandboxError('The command sandbox is on but could not prove it contains writes on this machine '
                           f'({detail}), so the command was not run. Run `python -m tools.write_sandbox check` '
                           'for details, or turn it off.')
    reason = _refusal(cwd)
    if reason:
        raise SandboxError(f'The command sandbox does not make {reason} writable ({cwd}). '
                           'Run the command from the project folder.')
    state = _load_state()
    root = _granted_ancestor(state, cwd) or cwd  # cwd=project/web still writes the whole project
    roots = [root]
    for extra in settings()['extra_write_roots']:
        if os.path.isdir(extra) and not _refusal(extra) and _key(extra) not in map(_key, roots):
            roots.append(extra)
    temp = _temp_for(root)
    os.makedirs(temp, exist_ok=True)
    sids = [_grant(state, root) for root in roots]
    sids.append(_grant(state, temp))
    env = {**env, 'TEMP': temp, 'TMP': temp}
    return launcher_argv(sids, argv), env, 'writes limited to cwd' + (' and extra_write_roots' if len(roots) > 1 else '')


def _cli(argv):
    command = argv[0] if argv else 'status'
    if command == 'status':
        data = settings()
        test = _load_state().get('self_test') or {}
        print(f"Command sandbox: {'on' if enabled() else 'off'}"
              + (f' (forced by {ENV_OVERRIDE})' if os.environ.get(ENV_OVERRIDE) else ''))
        print('Extra writable folders: ' + (', '.join(data['extra_write_roots']) or 'none'))
        print('Self-test: ' + ('not run' if not test else ('passed' if test.get('passed') else 'FAILED')
                               + (f" ({test.get('detail')})" if test.get('detail') else '')))
        return 0
    if command == 'check':
        passed, detail = self_test(force=True)
        print(('PASSED: ' if passed else 'FAILED: ') + detail)
        return 0 if passed else 1
    if command == 'on':
        passed, detail = self_test(force=True)
        if not passed:
            print('Not turned on: the self-test failed: ' + detail)
            return 1
        save_settings(enabled=True)
        print('Command sandbox on: commands can write only in their folder and a private temp folder.')
        return 0
    if command == 'off':
        save_settings(enabled=False)
        print('Command sandbox off.')
        return 0
    if command in ('allow', 'disallow') and len(argv) == 2:
        folder = os.path.realpath(argv[1])
        roots = [r for r in settings()['extra_write_roots'] if _key(r) != _key(folder)]
        if command == 'allow':
            reason = _refusal(folder)
            if reason or not os.path.isdir(folder):
                print(f'Not added: {folder} is ' + (reason or 'not a folder'))
                return 1
            roots.append(folder)
        save_settings(extra_write_roots=roots)
        print('Extra writable folders: ' + (', '.join(roots) or 'none'))
        return 0
    print(__doc__)
    return 2


if __name__ == '__main__':
    if sys.argv[1:2] == [LAUNCH]:
        _launcher_main(sys.argv[2:])
    else:
        sys.exit(_cli(sys.argv[1:]))
