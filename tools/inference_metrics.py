"""Read-only local runtime and system measurements; never loads a model."""
import json
import os
import subprocess
import psutil


def memory_snapshot():
    memory = psutil.virtual_memory()
    result = {'ram_used': memory.used, 'ram_total': memory.total}
    if os.name == 'nt':
        script = r"""
$used = (Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory -ErrorAction Stop | Measure-Object DedicatedUsage -Sum).Sum
$total = (Get-ChildItem 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}' | Get-ItemProperty -ErrorAction SilentlyContinue | Measure-Object 'HardwareInformation.qwMemorySize' -Sum).Sum
@{used=$used;total=$total} | ConvertTo-Json -Compress
"""
        try:
            response = subprocess.run(['powershell', '-NoProfile', '-Command', script],
                capture_output=True, text=True, timeout=5, creationflags=subprocess.CREATE_NO_WINDOW)
            gpu = json.loads(response.stdout)
            if isinstance(gpu.get('used'), (int,float)):result['vram_used']=gpu['used']
            if isinstance(gpu.get('total'), (int,float)) and gpu['total']>0:result['vram_total']=gpu['total']
        except (OSError, subprocess.TimeoutExpired, ValueError):
            result['vram_error']='Windows did not return GPU memory counters'
    else:
        gpu = linux_vram()
        if gpu:
            result['vram_used'], result['vram_total'] = gpu
    return result


def linux_vram(drm_root='/sys/class/drm'):
    """(used, total) bytes summed over GPUs, or None: amdgpu sysfs counters, else nvidia-smi."""
    from pathlib import Path
    used = total = 0
    for device in sorted(Path(drm_root).glob('card[0-9]*/device')):
        try:  # amdgpu (and Intel Arc with xe) publish these; a connector's 'device' has neither.
            card_used = int((device / 'mem_info_vram_used').read_text())
            card_total = int((device / 'mem_info_vram_total').read_text())
        except (OSError, ValueError):
            continue
        used, total = used + card_used, total + card_total
    if total:
        return used, total
    import shutil
    smi = shutil.which('nvidia-smi')
    if not smi:
        return None
    try:
        response = subprocess.run([smi, '--query-gpu=memory.used,memory.total', '--format=csv,noheader,nounits'],
                                  capture_output=True, text=True, timeout=5)
        rows = [line.split(',') for line in response.stdout.splitlines() if line.strip()]
        used = sum(int(row[0]) for row in rows) * 1024 * 1024
        total = sum(int(row[1]) for row in rows) * 1024 * 1024
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        return None
    return (used, total) if total else None


def runtime_snapshot():
    from tools import inference_backend
    if inference_backend.name() != 'llamacpp':
        info = inference_backend.metadata()
        return {'context_window': info['context'], 'loaded': inference_backend.runtime_loaded(),
                'quantization': None, 'draft_tokens': info.get('draft_tokens', 0)}
    from tools.llamacpp_backend import factory
    config = factory.configuration()
    from tools.llamacpp_backend.settings import chat_profile, context_window
    profile = chat_profile(config)
    result = {'context_window':context_window(config), 'loaded':False,
              'quantization':profile.get('quantization'), 'draft_tokens':config.get('default_draft',0)}
    if 'imatrix' in profile:result['imatrix']=profile['imatrix']  # absent on profiles saved before imatrix detection
    with factory._lock:
        manager = factory._manager
        if manager is not None and manager.current is not None:
            runtime=manager.current
            result['loaded']=manager.key is not None and manager.driver.alive(runtime)
            if result['loaded']:
                result['draft_tokens']=runtime['key'][1]
                props=getattr(manager.driver,'props',{})
                result['context_window']=props.get('default_generation_settings',{}).get('n_ctx',runtime['key'][0])
                result['quantization']=props.get('model_ftype') or result['quantization']
                try:result['runner_ram']=psutil.Process(runtime['process'].pid).memory_info().rss
                except psutil.Error:pass
    return result
