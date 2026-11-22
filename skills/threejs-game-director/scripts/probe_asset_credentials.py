#!/usr/bin/env python3
"""Print KEY=SET or KEY=MISSING for each asset provider, one line per key.

The literal SET/MISSING tokens are a contract the skills quote verbatim in
reports. Values are never printed.

On Windows a key saved with `setx` or System Properties after the app started is
in the registry but not in this process; it is reported as MISSING with a hint,
because the generation scripts would not see it either until the app restarts.
Elsewhere the shell-profile probe (probe_asset_credentials.sh) is used, since
keys exported only in a profile are often absent from the agent's environment.
"""
import os
from pathlib import Path
import subprocess
import sys

KEYS = ('TRIPO_API_KEY', 'GEMINI_API_KEY', 'ELEVENLABS_API_KEY')


def _windows_saved(key):
    import winreg
    places = ((winreg.HKEY_CURRENT_USER, r'Environment'),
              (winreg.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Control\Session Manager\Environment'))
    for hive, path in places:
        try:
            with winreg.OpenKey(hive, path) as handle:
                if str(winreg.QueryValueEx(handle, key)[0]).strip():
                    return True
        except OSError:
            continue
    return False


def main():
    if sys.platform != 'win32':
        script = Path(__file__).with_name('probe_asset_credentials.sh')
        return subprocess.run(['bash', str(script)], check=False).returncode
    for key in KEYS:
        if os.environ.get(key, '').strip():
            print(f'{key}=SET')
        elif _windows_saved(key):
            print(f'{key}=MISSING  # saved in Windows environment but not inherited; restart Verna')
        else:
            print(f'{key}=MISSING')
    return 0


if __name__ == '__main__':
    sys.exit(main())
