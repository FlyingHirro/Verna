"""Staged llama.cpp launcher. Default action only prints a plan; no app edits."""
import argparse,ctypes,hashlib,json,os,socket,subprocess,sys,time,urllib.request,uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
HERE=Path(__file__).resolve().parent
CONFIG=HERE/'profiles.json'
def read(path):return json.loads(Path(path).read_text(encoding='utf-8'))
def sha(path):
    with Path(path).open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()
def process_alive(pid):
    if os.name!='nt':raise RuntimeError('This staged launcher targets Windows')
    k=ctypes.WinDLL('kernel32',use_last_error=True)
    k.OpenProcess.restype=ctypes.c_void_p;k.OpenProcess.argtypes=[ctypes.c_uint32,ctypes.c_int,ctypes.c_uint32]
    k.GetExitCodeProcess.argtypes=[ctypes.c_void_p,ctypes.POINTER(ctypes.c_uint32)];k.CloseHandle.argtypes=[ctypes.c_void_p]
    handle=k.OpenProcess(0x1000,False,int(pid))
    if not handle:
        error=ctypes.get_last_error()
        if error==87:return False
        raise OSError(error,'Cannot verify whether the existing worker is alive')
    try:
        code=ctypes.c_uint32()
        if not k.GetExitCodeProcess(handle,ctypes.byref(code)):raise OSError(ctypes.get_last_error(),'Cannot read worker state')
        return code.value==259
    finally:k.CloseHandle(handle)
def command(config,profile):
    if config['host']!='127.0.0.1':raise ValueError('Localhost binding required')
    p=config['profiles'][profile]
    args=[config['executable'],'--model',p['model'],'--alias',p['alias'],'--host',config['host'],'--port',str(config['port']),
          '--no-webui','--offline','-c',str(p.get('runtime_context',32468)),'-np','1','--log-verbosity','4','--jinja',
          '--mmproj',config['projector'],
          '--flash-attn','auto','-b','1024','-ub','1024','--context-shift','--keep','4']
    draft=p.get('runtime_draft',3)
    if type(draft) is not int or draft<0:raise ValueError('Invalid draft count')
    if draft:
        args+=['--spec-type','draft-mtp','--spec-draft-n-max',str(draft),'--spec-draft-backend-sampling','--spec-draft-model',config['draft']]
    else:args+=['--spec-type','none']
    if p.get('adapter'):args+=['--lora',p['adapter']]
    return args
def preflight(config,profile):
    reasons=[];p=config['profiles'][profile]
    export=ROOT/'reports/v6-single-gguf-export/status.json'
    if export.exists():
        state=read(export)
        try:busy=state.get('status') in {'initializing','streaming_tensors','auditing_all_tensors_and_metadata'} and process_alive(state['pid'])
        except OSError as exc:
            return {'ready_to_start_isolated_validation':False,'reasons':[str(exc)],'production_switch_allowed':False}
        if busy:
            return {'ready_to_start_isolated_validation':False,'reasons':['The existing export still owns the work slot; wait without starting another job'],'production_switch_allowed':False}
    if p.get('experimental'):
        gate=HERE/'baseline-native-parity-review.json'
        if not gate.exists() or not read(gate).get('approved'):
            reasons.append('Experimental profile blocked until the baseline native parity review is approved')
    for label,path,digest in [('executable',config['executable'],config['executable_sha256']),('Vulkan backend',config['backend'],config['backend_sha256']),
                             ('model',p['model'],p['model_sha256']),('projector',config['projector'],config['projector_sha256']),
                             ('draft',config['draft'],config['draft_sha256'])]:
        if not Path(path).is_file():reasons.append(f'Missing {label}: {path}')
        elif sha(path)!=digest:reasons.append(f'Hash mismatch: {label}')
    if p.get('adapter'):
        if not Path(p['adapter']).is_file() or sha(p['adapter'])!=p['adapter_sha256']:reasons.append('Adapter missing/hash mismatch')
    try:
        with urllib.request.urlopen('http://127.0.0.1:11434/api/ps',timeout=3) as response:models=json.load(response).get('models',[])
        if models:reasons.append('Ollama has loaded models; do not overlap GPU users')
    except OSError:pass
    try:
        with socket.socket() as sock:sock.bind((config['host'],config['port']))
    except OSError:reasons.append('Migration port is occupied; do not replace its owner')
    return {'ready_to_start_isolated_validation':not reasons,'reasons':reasons,'production_switch_allowed':False}
def run(config,profile):
    result=preflight(config,profile)
    if result['reasons']:raise RuntimeError(json.dumps(result,ensure_ascii=False))
    folder=ROOT/'reports/llamacpp-transition-runs'/f'{time.strftime("%Y%m%d-%H%M%S")}-{uuid.uuid4().hex[:8]}'
    folder.mkdir(parents=True);args=command(config,profile)
    backend=Path(config['backend']);env=os.environ.copy();env['GGML_BACKEND_PATH']=str(backend)
    env['PATH']=str(backend.parent.parent)+os.pathsep+str(backend.parent)+os.pathsep+env.get('PATH','')
    state={'profile':profile,'phase':'isolated_native_validation','production_switched':False,'command':args,'controller_pid':os.getpid()}
    path=folder/'status.json'
    def save():path.write_text(json.dumps(state,indent=2))
    startup=subprocess.STARTUPINFO();startup.dwFlags|=subprocess.STARTF_USESHOWWINDOW;startup.wShowWindow=0
    with (folder/'runner.log').open('w',encoding='utf-8') as log:
        child=subprocess.Popen(args,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,env=env,startupinfo=startup)
        state.update(runner_pid=child.pid,status='loading');save()
        try:
            deadline=time.monotonic()+240
            while time.monotonic()<deadline:
                if child.poll() is not None:raise RuntimeError('Runner exited during load; inspect saved log')
                try:
                    with urllib.request.urlopen(f'http://127.0.0.1:{config["port"]}/health',timeout=3) as response:health=json.load(response)
                    if health.get('status')=='ok':break
                except OSError:pass
                time.sleep(2)
            else:raise TimeoutError('Runner health timeout')
            state.update(status='ready_for_tests',health=health);save()
            print(json.dumps({'endpoint':f'http://127.0.0.1:{config["port"]}/v1','run':str(folder),'production_switched':False}),flush=True)
            child.wait();state.update(status='exited',exit_code=child.returncode)
        finally:
            if child.poll() is None:
                child.terminate()
                try:child.wait(timeout=20)
                except subprocess.TimeoutExpired:child.kill();child.wait()
            state.update(status='stopped',exit_code=child.returncode);save()
def main():
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=['plan','preflight','run'],nargs='?',default='plan')
    parser.add_argument('--profile',default='production_v5');args=parser.parse_args();config=read(CONFIG)
    if args.action=='plan':print(json.dumps({'command':command(config,args.profile),'no_process_started':True,'production_switched':False},indent=2))
    elif args.action=='preflight':print(json.dumps(preflight(config,args.profile),indent=2))
    else:run(config,args.profile)
if __name__=='__main__':main()
