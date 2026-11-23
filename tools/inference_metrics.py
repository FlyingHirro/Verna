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
    return result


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
