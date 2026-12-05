"""Own and serialize local inference processes; never replay a failed request."""
import copy,ctypes,hashlib,json,os,re,socket,subprocess,threading,time,uuid,urllib.request
from contextlib import contextmanager
from pathlib import Path
from .settings import chat_profile, draft_mode, RUNTIME_DEFAULTS


class RuntimeLoadError(ValueError):
    """A load failure with the runner diagnostic and log location."""

def command(config,profile=None):
    """Build a command from settings and model capabilities."""
    if config['host']!='127.0.0.1':raise ValueError('Localhost binding required')
    p=config['profiles'][profile] if profile else chat_profile(config)
    runtime={**RUNTIME_DEFAULTS,**config.get('runtime',{})}
    args=[config['executable'],'--model',p['model'],'--alias',p['alias'],'--host',config['host'],'--port',str(config['port']),
          '--no-webui','--offline','-c',str(p.get('runtime_context',config.get('default_context',32768))),'-np','1','--log-verbosity','2','--jinja',
          '--reasoning-format','deepseek','--flash-attn',runtime['flash_attention'],
          '-b',str(runtime['batch_size']),'-ub',str(runtime['ubatch_size']),
          '-ngl',str(runtime['gpu_layers']),'--cache-type-k',runtime['cache_type_k'],'--cache-type-v',runtime['cache_type_v']]
    if config.get('runtime_device'):
        args += ['--device', config['runtime_device']]
    if runtime['inkling2_cpu_non_loop_experts'] and p.get('architecture') == 'inkling2_loop':
        # Keep the repeated blocks (6–17) on the GPU. CPU placement of their
        # experts can corrupt long-prompt inference in llama.cpp (#32755).
        args += ['--override-tensor', r'blk\.([0-5]|1[8-9]|2[0-3])\.ffn_.*_exps=CPU']
    if runtime['threads']:args+=['--threads',str(runtime['threads'])]
    if runtime.get('prompt_snapshots'):
        from .prompt_cache import SNAPSHOT_DIR
        SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
        args+=['--slot-save-path',str(SNAPSHOT_DIR)]
    if config.get('projector'):args+=['--mmproj',config['projector']]
    draft=p.get('runtime_draft',config.get('default_draft',0))
    if type(draft) is not int or draft<0:raise ValueError('Invalid draft count')
    if draft:
        mode=draft_mode(config,draft)
        args+=['--spec-type','draft-mtp' if mode=='mtp' else 'draft-simple','--spec-draft-n-max',str(draft)]
        if config.get('draft'):args+=['--spec-draft-model',config['draft']]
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
            if self.current is not None and not self.driver.alive(self.current):
                self.driver.stop(self.current);self.current=None;self.key=None
            if self.current is not None and self.key!=key:
                self._save_before_stop();self.driver.stop(self.current);self.current=None;self.key=None
            if self.current is None:
                if self.guard is None:self.guard=self.driver.acquire_guard(check)
                try:
                    check();self.current=self.driver.start(key,check)
                    self.driver.wait_ready(self.current,check);check();self.key=key;self.fault=None
                except BaseException as exc:
                    if self.current is not None:self.driver.stop(self.current)
                    self.current=None;self.key=None;self.fault=f'{type(exc).__name__}: {exc}'
                    if self.guard is not None:self.driver.release_guard(self.guard);self.guard=None
                    raise
            yield self.driver.descriptor(self.current)
        finally:self.lock.release()
    def _save_before_stop(self):
        # The conversation in the slot keeps its KV across restarts/unloads/exit.
        hook=getattr(self.driver,'before_stop',None)
        if hook is not None and self.current is not None:
            try:hook(self.current)
            except Exception as exc:print(f'[prompt cache] save before stop failed: {type(exc).__name__}: {exc}')
    def close(self):
        with self.lock:
            try:
                if self.current is not None:self._save_before_stop();self.driver.stop(self.current)
            finally:
                self.current=None;self.key=None;self.fault=None
                if self.guard is not None:self.driver.release_guard(self.guard);self.guard=None

class WindowsJob:
    """Kill owned children on controller exit; never attach an existing process.

    ``ui_restrictions`` (JOB_OBJECT_UILIMIT_* flags) confines sandboxed commands: it also
    makes an unhandled crash end the process instead of waiting on an error dialog."""
    def __init__(self,process,ui_restrictions=0):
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
        limits=Extended();limits.basic.flags=0x2000|(0x400 if ui_restrictions else 0)
        ui=w.DWORD(ui_restrictions)  # JOBOBJECT_BASIC_UI_RESTRICTIONS, information class 4
        if (not self.k.SetInformationJobObject(self.handle,9,ctypes.byref(limits),ctypes.sizeof(limits))
                or ui_restrictions and not self.k.SetInformationJobObject(self.handle,4,ctypes.byref(ui),ctypes.sizeof(ui))
                or not self.k.AssignProcessToJobObject(self.handle,w.HANDLE(int(process._handle)))):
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
        # Shared, stamp-keyed digest cache (settings.file_hash): a new driver no
        # longer re-hashes a multi-GB GGUF that has not changed.
        from .settings import file_hash
        if file_hash(path,check)!=expected:raise ValueError('Runtime source hash mismatch: '+str(path))
        self.verified[stamp]=expected
    def start(self,key,check):
        context,draft=key;c=self.config;p=chat_profile(c)
        for name in ('executable','backend'):
            self.verify(c[name],c[name+'_sha256'],check)
        self.verify(p['model'],p['model_sha256'],check)
        for name in ('projector','draft'):
            if c.get(name) and (name!='draft' or draft):self.verify(c[name],c[name+'_sha256'],check)
        check()
        with socket.socket() as sock:sock.bind((c['host'],c['port']))
        configured=copy.deepcopy(c);chat_profile(configured).update(runtime_context=context,runtime_draft=draft)
        args=command(configured);folder=self.root/(time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]);folder.mkdir()
        if p.get('architecture')=='gemma4':
            from .model_library import read_metadata
            from .chat_templates import gemma_thinking_template
            template=read_metadata(p['model']).get('tokenizer.chat_template','')
            fixed=gemma_thinking_template(template)
            if fixed!=template:
                path=folder/'chat-template.jinja';path.write_text(fixed,encoding='utf-8')
                args+=['--chat-template-file',str(path)]
        (folder/'command.json').write_text(json.dumps(args,indent=2));log=(folder/'runner.log').open('w',encoding='utf-8')
        backend=Path(c['backend']);env=os.environ.copy();env['GGML_BACKEND_PATH']=str(backend)
        library_dirs = [backend.parent.parent, backend.parent, *c.get('runtime_library_dirs', ())]
        env['PATH'] = os.pathsep.join([*(str(path) for path in library_dirs), env.get('PATH', '')])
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
    def load_error(self,runtime,message):
        path=runtime['folder']/'runner.log'
        try:
            with path.open('rb') as stream:
                stream.seek(max(0,path.stat().st_size-12000))
                tail=stream.read().decode('utf-8',errors='replace')
            errors=[line.strip() for line in tail.splitlines() if re.search(r'\bE\b|error|failed|invalid|unsupported|not support',line,re.I)]
            detail='\n'.join((errors or tail.splitlines())[-6:])[-2400:]
        except OSError:detail=''
        return RuntimeLoadError(f'{message}\n{detail}\nLog: {path}')

    def wait_ready(self,runtime,check):
        deadline=time.monotonic()+240
        while time.monotonic()<deadline:
            check()
            if not self.alive(runtime):raise self.load_error(runtime,'llama.cpp encerrou ao carregar o modelo.')
            try:
                if self.get('/health').get('status')=='ok':break
            except urllib.error.URLError:pass
            time.sleep(.1)
        else:raise self.load_error(runtime,'llama.cpp excedeu o tempo de carregamento.')
        props=self.get('/props');expected=chat_profile(self.config)['alias']
        if props.get('model_alias')!=expected:raise ValueError('Runtime model identity mismatch')
        requested=runtime['key'][0];allocated=((requested+255)//256)*256
        (runtime['folder']/'props.json').write_text(json.dumps(props,indent=2))
        if props.get('default_generation_settings',{}).get('n_ctx')!=allocated:raise ValueError('Runtime reported a different context allocation')
        self.props=props
        (runtime['folder']/'context-allocation.json').write_text(json.dumps({'requested_context':requested,'allocated_context':allocated,'padding_multiple':256},indent=2))
    def descriptor(self,runtime):
        p=chat_profile(self.config);alias=p['alias'];caps=getattr(self,'props',{}).get('chat_template_caps') or {}
        return {'url':f'http://127.0.0.1:{self.config["port"]}','context':runtime['key'][0],'draft_tokens':runtime['key'][1],
                'aliases':[alias,alias+':latest'],'server_alias':alias,'thinking_default':p.get('thinking_default',True in p.get('thinking_values',[False,True])),
                'thinking_values':p.get('thinking_values',[False,True]),
                'thinking_verified':caps.get('supports_thinking',any(p.get('thinking_values',[False,True]))),
                'thinking_toggle':p.get('thinking_toggle',len(p.get('thinking_values',[False,True]))>1),
                'vision_verified':bool(self.config.get('projector')),'family':p.get('architecture','unknown'),
                'system':self.config.get('system',''),
                'runner_pid':runtime['process'].pid,'run_folder':str(runtime['folder'])}
    def before_stop(self,runtime):
        if not self.config.get('profiles') or not self.alive(runtime):return
        from .prompt_cache import shared,fingerprint
        descriptor=self.descriptor(runtime)
        if 'runner_pid' in descriptor:
            shared(self.config).save_holder(descriptor['url'],fingerprint(self.config,descriptor),descriptor['runner_pid'])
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
        env=os.environ.copy();env.pop('GGML_BACKEND_PATH',None)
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
            if not self.alive(runtime):raise self.load_error(runtime,'O servidor de embeddings encerrou ao carregar.')
            try:
                if self.get('/health').get('status')=='ok':
                    if self.get('/props').get('model_alias')!=self.config['embedding']['alias']:
                        raise ValueError('Embedding runtime identity mismatch')
                    return
            except urllib.error.URLError:pass
            time.sleep(.1)
        raise self.load_error(runtime,'O servidor de embeddings excedeu o tempo de carregamento.')
    def descriptor(self,runtime):
        return {'url':f'http://127.0.0.1:{self.config["embedding"]["port"]}'}
