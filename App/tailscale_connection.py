"""Read the local Tailscale connection without changing VPN settings."""

import json
import os
import shutil
import subprocess
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path


TAILSCALE_IPV4 = IPv4Network('100.64.0.0/10')


def local_ipv4():
    cli = None
    if os.name == 'nt':
        for variable in ('ProgramW6432', 'ProgramFiles', 'ProgramFiles(x86)'):
            directory = os.environ.get(variable)
            if directory:
                candidate = Path(directory) / 'Tailscale' / 'tailscale.exe'
                if candidate.is_file():
                    cli = str(candidate)
                    break
    cli = cli or shutil.which('tailscale')
    if not cli:
        return None
    try:
        result = subprocess.run([cli, 'status', '--json'], capture_output=True, check=True,
                                timeout=3, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        status = json.loads(result.stdout)
        if status.get('BackendState') != 'Running':
            return None
        for value in status.get('TailscaleIPs') or []:
            try:
                address = IPv4Address(value)
            except ValueError:
                continue
            if address in TAILSCALE_IPV4:
                return str(address)
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError, TypeError):
        pass
    return None
