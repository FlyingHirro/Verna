"""One owned serial GPU runtime; exact application profiles, no request retry."""
import copy,ctypes,hashlib,json,os,re,socket,subprocess,threading,time,uuid,urllib.request
from contextlib import contextmanager
from pathlib import Path

REQUIRED_PROFILES={(131072,2),(131072,0),(32768,2),(32768,0),(16384,3),(32768,3),(32468,3),(2048,0)}

def command(config,profile):
    """Build the owned chat runner command without the retired migration CLI."""
    if config['host']!='127.0.0.1':raise ValueError('Localhost binding required')
    p=config['profiles'][profile]
    args=[config['executable'],'--model',p['model'],'--alias',p['alias'],'--host',config['host'],'--port',str(config['port']),
          '--no-webui','--offline','-c',str(p.get('runtime_context',32468)),'-np','1','--log-verbosity','4','--jinja',
          '--flash-attn','auto','-b','1024','-ub','1024','--context-shift','--keep','4']
    if config.get('projector'):args+=['--mmproj',config['projector']]
    draft=p.get('runtime_draft',3)
    if type(draft) is not int or draft<0:raise ValueError('Invalid draft count')
    if draft:
        args+=['--spec-type','draft-mtp','--spec-draft-n-max',str(draft),'--spec-draft-backend-sampling','--spec-draft-model',config['draft']]
    else:args+=['--spec-type','none']
    if p.get('adapter'):args+=['--lora',p['adapter']]
    return args

class RuntimeSupervisor:
    def __init__(self,driver):
        self.driver=driver;self.lock=threading.Lock();self.current=None;self.key=None;self.guard=None;self.fault=None
    @contextmanager
    def lease(self,context,draft,check=lambda:None):
        key=(context,draft)
        if type(context) is not int or type(draft) is not int or not 512<=context<=1048576 or not 0<=draft<=16:raise ValueError('Invalid application runtime profile')
        while not self.lock.acquire(timeout=.05):check()
        try:
            check()
            if self.fault:raise RuntimeError('Supervisor is faulted; no automatic retry: '+self.fault)
            if self.current is not None and not self.driver.alive(self.current):
                self.fault='Owned runtime exited unexpectedly';raise RuntimeError(self.fault)
            if self.current is not None and self.key!=key:
                self.driver.stop(self.current);self.current=None;self.key=None
            if self.current is None:
                if self.guard is None:self.guard=self.driver.acquire_guard(check)
                try:
                    check();self.current=self.driver.start(key,check)
                    self.driver.wait_ready(self.current,check);check();self.key=key
                except BaseException as exc:
                    if self.current is not None:self.driver.stop(self.current)
                    self.current=None;self.key=None;self.fault=f'{type(exc).__name__}: {exc}'
                    raise
            yield self.driver.descriptor(self.current)
        finally:self.lock.release()
    def close(self):
        with self.lock:
            try:
                if self.current is not None:self.driver.stop(self.current)
            finally:
                self.current=None;self.key=None
                if self.guard is not None:self.driver.release_guard(self.guard);self.guard=None

class WindowsJob:
    """Kill owned children on controller exit; never attach an existing process."""
    def __init__(self,process):
        from ctypes import wintypes as w
        class Basic(ctypes.Structure):
            _fields_=[('process_time',ctypes.c_int64),('job_time',ctypes.c_int64),('flags',w.DWORD),('min_ws',ctypes.c_size_t),('max_ws',ctypes.c_size_t),('active',w.DWORD),('affinity',ctypes.c_size_t),('priority',w.DWORD),('scheduling',w.DWORD)]
        class IO(ctypes.Structure):_fields_=[(name,ctypes.c_uint64) for name in ('read_ops','write_ops','other_ops','read_bytes','write_bytes','other_bytes')]
        class Extended(ctypes.Structure):_fields_=[('basic',Basic),('io',IO),('process_mem',ctypes.c_size_t),('job_mem',ctypes.c_size_t),('peak_process',ctypes.c_size_t),('peak_job',ctypes.c_size_t)]
        self.k=ctypes.WinDLL('kernel32',use_last_error=True)
        self.k.CreateJobObjectW.restype=w.HANDLE;self.k.CreateJobObjectW.argtypes=[ctypes.c_void_p,w.LPCWSTR]
        self.k.SetInformationJobObject.argtypes=[w.HANDLE,ctypes.c_int,ctypes.c_void_p,w.DWORD]
        self.k.AssignProcessToJobObject.argtypes=[w.HANDLE,w.HANDLE];self.k.CloseHandle.argtypes=[w.HANDLE]
        self.handle=self.k.CreateJobObjectW(None,None)
        if not self.handle:raise ctypes.WinError(ctypes.get_last_error())
        limits=Extended();limits.basic.flags=0x2000
        if not self.k.SetInformationJobObject(self.handle,9,ctypes.byref(limits),ctypes.sizeof(limits)) or not self.k.AssignProcessToJobObject(self.handle,w.HANDLE(int(process._handle))):
            error=ctypes.get_last_error();self.close();raise ctypes.WinError(error)
    def close(self):
        if self.handle:self.k.CloseHandle(self.handle);self.handle=None

class WindowsRuntimeDriver:
    def __init__(self,config,root=None):
        if os.name!='nt':raise RuntimeError('Windows driver required')
        self.config=copy.deepcopy(config)
        self.workspace=Path(config.get('artifact_workspace',Path(__file__).resolve().parents[2]))
        self.root=Path(root or self.workspace/'.runtime/llamacpp-runtimes')
        self.root.mkdir(parents=True,exist_ok=True);self.verified={}
    def acquire_guard(self,check):
        import msvcrt
        check();stream=(self.root/'runtime-owner.lock').open('a+b')
        if stream.seek(0,2)==0:stream.write(b'0');stream.flush()
        stream.seek(0)
        try:msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:stream.close();raise RuntimeError('Another runtime controller owns the GPU slot')
        return stream
    def release_guard(self,stream):
        import msvcrt
        try:stream.seek(0);msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
        finally:stream.close()
    def verify(self,path,expected,check):
        path=Path(path);stat=path.stat();stamp=(str(path),stat.st_size,stat.st_mtime_ns)
        if self.verified.get(stamp)==expected:return
        digest=hashlib.sha256()
        with path.open('rb') as stream:
            while chunk:=stream.read(8*1024*1024):check();digest.update(chunk)
        if digest.hexdigest()!=expected:raise ValueError('Runtime source hash mismatch: '+str(path))
        self.verified[stamp]=expected
    def start(self,key,check):
        context,draft=key;c=self.config;p=c['profiles']['production_v5']
        if p.get('experimental') or p.get('adapter'):raise ValueError('Supervisor supports baseline V5 only at this stage')
        for name in ('executable','backend'):
            self.verify(c[name],c[name+'_sha256'],check)
        self.verify(p['model'],p['model_sha256'],check)
        for name in ('projector','draft'):
            if c.get(name):self.verify(c[name],c[name+'_sha256'],check)
        check()
        with socket.socket() as sock:sock.bind((c['host'],c['port']))
        configured=copy.deepcopy(c);configured['profiles']['production_v5'].update(runtime_context=context,runtime_draft=draft)
        args=command(configured,'production_v5');folder=self.root/(time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]);folder.mkdir()
        (folder/'command.json').write_text(json.dumps(args,indent=2));log=(folder/'runner.log').open('w',encoding='utf-8')
        backend=Path(c['backend']);env=os.environ.copy();env['GGML_BACKEND_PATH']=str(backend)
        env['PATH']=str(backend.parent.parent)+os.pathsep+str(backend.parent)+os.pathsep+env.get('PATH','')
        startup=subprocess.STARTUPINFO();startup.dwFlags|=subprocess.STARTF_USESHOWWINDOW;startup.wShowWindow=0
        process=None
        try:
            process=subprocess.Popen(args,cwd=self.workspace,stdout=log,stderr=subprocess.STDOUT,env=env,startupinfo=startup)
            job=WindowsJob(process)
        except BaseException:
            if process is not None and process.poll() is None:process.terminate();process.wait(timeout=20)
            log.close();raise
        return {'process':process,'job':job,'log':log,'folder':folder,'key':key,'command':args}
    def alive(self,runtime):return runtime['process'].poll() is None
    def get(self,path):
        with urllib.request.urlopen(f'http://127.0.0.1:{self.config["port"]}'+path,timeout=2) as response:return json.load(response)
    def wait_ready(self,runtime,check):
        deadline=time.monotonic()+240
        while time.monotonic()<deadline:
            check()
            if not self.alive(runtime):raise RuntimeError('Owned runner exited during load')
            try:
                if self.get('/health').get('status')=='ok':break
            except urllib.error.URLError:pass
            time.sleep(.1)
        else:raise TimeoutError('Owned runner health timeout')
        props=self.get('/props');expected=self.config['profiles']['production_v5']['alias']
        if props.get('model_alias')!=expected:raise ValueError('Runtime model identity mismatch')
        # Pinned llama-context.cpp f174553e1 pads allocation to 256 tokens.
        # Keep the requested logical profile; accept only its exact padded size.
        requested=runtime['key'][0];allocated=((requested+255)//256)*256
        (runtime['folder']/'props.json').write_text(json.dumps(props,indent=2))
        if props.get('default_generation_settings',{}).get('n_ctx')!=allocated:raise ValueError('Runtime reported a different context allocation')
        text=(runtime['folder']/'runner.log').read_text(encoding='utf-8')
        if not re.search(r'n_ctx\s*=\s*'+str(allocated)+r'\b',text):raise ValueError('Actual context allocation not preserved')
        # Layer counts and GPU placement vary by architecture and available VRAM.
        self.props=props
        (runtime['folder']/'context-allocation.json').write_text(json.dumps({'requested_context':requested,'allocated_context':allocated,'padding_multiple':256,'source_revision':'f174553e1'},indent=2))
    def descriptor(self,runtime):
        alias=self.config['profiles']['production_v5']['alias']
        p=self.config['profiles']['production_v5'];caps=getattr(self,'props',{}).get('chat_template_caps') or {}
        return {'url':f'http://127.0.0.1:{self.config["port"]}','context':runtime['key'][0],'draft_tokens':runtime['key'][1],
                'aliases':[alias,alias+':latest'],'server_alias':alias,'thinking_default':True in p.get('thinking_values',[False,True]),
                'thinking_verified':caps.get('supports_thinking',True in p.get('thinking_values',[False,True])),
                'thinking_toggle':len(p.get('thinking_values',[False,True]))>1,
                'vision_verified':bool(self.config.get('projector')),'family':p.get('architecture','unknown'),
                'system':self.config.get('system',''),
                'runner_pid':runtime['process'].pid,'run_folder':str(runtime['folder'])}
    def stop(self,runtime):
        process=runtime['process']
        try:
            if process.poll() is None:
                process.terminate()
                try:process.wait(timeout=20)
                except subprocess.TimeoutExpired:process.kill();process.wait(timeout=10)
        finally:
            runtime['job'].close();runtime['log'].close()
            (runtime['folder']/'exit.json').write_text(json.dumps({'owned_runner_pid':process.pid,'exit_code':process.returncode,'stopped_by_owner':True},indent=2))


class EmbeddingRuntimeDriver(WindowsRuntimeDriver):
    """Small CPU encoder stays resident alongside the owned GPU chat runtime."""
    def start(self,key,check):
        c=self.config;e=c['embedding']
        for path,digest in ((c['executable'],c['executable_sha256']), (e['model'],e['model_sha256'])):
            self.verify(path,digest,check)
        check()
        with socket.socket() as sock:sock.bind((c['host'],e['port']))
        args=[c['executable'],'--model',e['model'],'--alias',e['alias'],
              '--host',c['host'],'--port',str(e['port']),'--no-webui','--offline',
              '--embedding','--pooling','mean','-ngl','0','-c',str(e.get('context',2048)),
              '-b',str(e.get('context',2048)),'-ub',str(e.get('context',2048)),'-np','1']
        folder=self.root/(time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]);folder.mkdir()
        (folder/'command.json').write_text(json.dumps(args,indent=2));log=(folder/'runner.log').open('w',encoding='utf-8')
        env=os.environ.copy();env['GGML_BACKEND_PATH']=str(Path(c['executable']).parent)
        env['PATH']=str(Path(c['executable']).parent)+os.pathsep+env.get('PATH','')
        process=None
        try:
            process=subprocess.Popen(args,cwd=folder,stdout=log,stderr=subprocess.STDOUT,env=env,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
            job=WindowsJob(process)
        except BaseException:
            if process is not None and process.poll() is None:process.terminate();process.wait(timeout=20)
            log.close();raise
        return {'process':process,'job':job,'log':log,'folder':folder,'key':key,'command':args}
    def get(self,path):
        with urllib.request.urlopen(f'http://127.0.0.1:{self.config["embedding"]["port"]}'+path,timeout=2) as response:return json.load(response)
    def wait_ready(self,runtime,check):
        deadline=time.monotonic()+60
        while time.monotonic()<deadline:
            check()
            if not self.alive(runtime):raise RuntimeError('Embedding runner exited; inspect '+str(runtime['folder']))
            try:
                if self.get('/health').get('status')=='ok':
                    if self.get('/props').get('model_alias')!=self.config['embedding']['alias']:
                        raise ValueError('Embedding runtime identity mismatch')
                    return
            except urllib.error.URLError:pass
            time.sleep(.1)
        raise TimeoutError('Embedding runner health timeout')
    def descriptor(self,runtime):
        return {'url':f'http://127.0.0.1:{self.config["embedding"]["port"]}'}
