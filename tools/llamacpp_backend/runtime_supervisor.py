"""Own and serialize local inference processes; never replay a failed request."""
import copy,ctypes,hashlib,json,os,re,signal,socket,subprocess,threading,time,uuid,urllib.request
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
          '-ngl',str(runtime['gpu_layers']),'--cache-type-k',runtime['cache_type_k'],'--cache-type-v',runtime['cache_type_v'],
          '--load-mode',runtime['load_mode']]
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

class ProcessGroup:
    """POSIX counterpart of WindowsJob: the child leads its own session (spawn_options),
    and close() kills whatever is left of that group, descendants included.

    Unlike a job object, nothing kills the group if this controller crashes; the next
    controller reaps such runners when it takes the guard (RunnerLedger)."""
    def __init__(self,process):self.pid=process.pid
    def close(self):
        if self.pid is None:return
        try:os.killpg(self.pid,signal.SIGKILL)
        except (ProcessLookupError,PermissionError):pass
        self.pid=None


def port_free(host,port):
    """Raise OSError if something listens on the port. On POSIX the probe sets SO_REUSEADDR,
    as llama-server does: without it, connections of a runner stopped moments ago (TIME_WAIT)
    make the port look taken. On Windows that option would let the probe share a live port."""
    with socket.socket() as sock:
        if os.name!='nt':sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
        sock.bind((host,port))


def own(process):
    """Tie a just-started child (and its descendants) to this controller."""
    return WindowsJob(process) if os.name=='nt' else ProcessGroup(process)


def spawn_options():
    """Popen options for an owned runner: no console window on Windows, its own process
    group elsewhere (so stopping it also stops anything it started)."""
    if os.name=='nt':return {'creationflags':subprocess.CREATE_NO_WINDOW}
    return {'start_new_session':True}


def library_env(env,folders):
    """Put the runtime's library folders first: PATH finds DLLs on Windows,
    LD_LIBRARY_PATH finds shared objects on Linux."""
    name='PATH' if os.name=='nt' else 'LD_LIBRARY_PATH'
    env[name]=os.pathsep.join([*(str(folder) for folder in folders),*([env[name]] if env.get(name) else [])])
    return env


class RunnerLedger:
    """Runners this controller started, kept in the runtime folder (POSIX only).

    A job object kills Windows runners when their controller dies, however it dies. On
    POSIX a crashed controller leaves llama-server holding the GPU and the port, so the
    next controller, once it holds the guard (no other controller is alive), stops every
    recorded runner that is still the same process (pid and start time)."""
    def __init__(self,root):self.path=Path(root)/'owned-runners.json'
    def _load(self):
        try:data=json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError,ValueError):return {}
        return data if isinstance(data,dict) else {}
    def _save(self,data):
        if data:self.path.write_text(json.dumps(data),encoding='utf-8')
        else:self.path.unlink(missing_ok=True)
    def add(self,process):
        if os.name=='nt':return
        import psutil
        try:started=psutil.Process(process.pid).create_time()
        except psutil.Error:return
        data=self._load();data[str(process.pid)]=started;self._save(data)
    def remove(self,process):
        if os.name=='nt':return
        data=self._load()
        if data.pop(str(process.pid),None) is not None:self._save(data)
    def reap(self):
        """Stop runners left by a controller that did not shut down. Returns their pids."""
        if os.name=='nt':return []
        import psutil
        stopped=[]
        for pid,started in self._load().items():
            try:
                runner=psutil.Process(int(pid))
                if abs(runner.create_time()-float(started))>1:continue  # pid reused
                os.killpg(runner.pid,signal.SIGKILL);stopped.append(runner)
            except (psutil.Error,ValueError,ProcessLookupError,PermissionError):pass
        # SIGKILL is asynchronous: wait until they are gone, or the port is still taken.
        psutil.wait_procs(stopped,timeout=10)
        self._save({})
        return [runner.pid for runner in stopped]


class RuntimeDriver:
    def __init__(self,config,root=None):
        self.config=copy.deepcopy(config)
        self.workspace=Path(config.get('artifact_workspace',Path(__file__).resolve().parents[2]))
        self.root=Path(root or self.workspace/'.runtime/llamacpp-runtimes')
        self.root.mkdir(parents=True,exist_ok=True);self.verified={};self.ledger=RunnerLedger(self.root)
    def acquire_guard(self,check):
        check();stream=(self.root/'runtime-owner.lock').open('a+b')
        if stream.seek(0,2)==0:stream.write(b'0');stream.flush()
        stream.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:stream.close();raise RuntimeError('Another runtime controller owns the GPU slot')
        stale=self.ledger.reap()
        if stale:print(f'[runtime] stopped runner(s) left by a previous controller: {stale}')
        return stream
    def release_guard(self,stream):
        try:
            if os.name=='nt':
                import msvcrt
                stream.seek(0);msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(),fcntl.LOCK_UN)
        finally:stream.close()
    def verify(self,path,expected,check):
        path=Path(path);stat=path.stat();stamp=(str(path),stat.st_size,stat.st_mtime_ns)
        if self.verified.get(stamp)==expected:return
        # Shared, stamp-keyed digest cache (settings.file_hash): a new driver no
        # longer re-hashes a multi-GB GGUF that has not changed.
        from .settings import file_hash
        if file_hash(path,check)!=expected:
            again='verna --setup with the same path' if os.name!='nt' else 'Configurações → Modelo e inferência'
            raise ValueError(f'Runtime source hash mismatch: {path} changed since it was chosen. '
                             f'If you replaced it yourself (an update or rebuild), choose it again ({again}).')
        self.verified[stamp]=expected
    def start(self,key,check):
        context,draft=key;c=self.config;p=chat_profile(c)
        # A Linux llama-server often has its GPU backend built in: no separate library.
        for name in ('executable','backend'):
            if c.get(name) or name=='executable':self.verify(c[name],c[name+'_sha256'],check)
        self.verify(p['model'],p['model_sha256'],check)
        for name in ('projector','draft'):
            if c.get(name) and (name!='draft' or draft):self.verify(c[name],c[name+'_sha256'],check)
        check()
        port_free(c['host'],c['port'])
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
        env=os.environ.copy()
        if c.get('backend'):
            backend=Path(c['backend']);env['GGML_BACKEND_PATH']=str(backend)
            library_dirs=[backend.parent.parent,backend.parent]
        else:
            library_dirs=[Path(c['executable']).parent]
        library_env(env,[*library_dirs,*c.get('runtime_library_dirs',())])
        if os.name=='nt':
            startup=subprocess.STARTUPINFO();startup.dwFlags|=subprocess.STARTF_USESHOWWINDOW;startup.wShowWindow=0
            options={'startupinfo':startup}
        else:options=spawn_options()
        process=None
        try:
            process=subprocess.Popen(args,cwd=self.workspace,stdout=log,stderr=subprocess.STDOUT,env=env,**options)
            job=own(process);self.ledger.add(process)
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
            runtime['job'].close();runtime['log'].close();self.ledger.remove(process)
            (runtime['folder']/'exit.json').write_text(json.dumps({'owned_runner_pid':process.pid,'exit_code':process.returncode,'stopped_by_owner':True},indent=2))


WindowsRuntimeDriver=RuntimeDriver  # Former name, from when only Windows was supported.


class EmbeddingRuntimeDriver(RuntimeDriver):
    """Small CPU encoder stays resident alongside the owned GPU chat runtime."""
    def start(self,key,check):
        c=self.config;e=c['embedding']
        for path,digest in ((c['executable'],c['executable_sha256']), (e['model'],e['model_sha256'])):
            self.verify(path,digest,check)
        check()
        port_free(c['host'],e['port'])
        args=[c['executable'],'--model',e['model'],'--alias',e['alias'],
              '--host',c['host'],'--port',str(e['port']),'--no-webui','--offline',
              '--embedding','--pooling','mean','-ngl','0','-c',str(e.get('context',2048)),
              '-b',str(e.get('context',2048)),'-ub',str(e.get('context',2048)),'-np','1',
              # -ngl 0 alone still runs big batches on the GPU and keeps 6 GPU queues open
              # for the server's whole life; on 2026-12-11 the GPU firmware hung removing
              # one (MES REMOVE_QUEUE) and took Strata down. No device: no queues.
              '--device','none',
              '--load-mode',{**RUNTIME_DEFAULTS,**c.get('runtime',{})}['load_mode']]
        folder=self.root/(time.strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]);folder.mkdir()
        (folder/'command.json').write_text(json.dumps(args,indent=2));log=(folder/'runner.log').open('w',encoding='utf-8')
        env=os.environ.copy();env.pop('GGML_BACKEND_PATH',None)
        library_env(env,[Path(c['executable']).parent])
        process=None
        try:
            process=subprocess.Popen(args,cwd=folder,stdout=log,stderr=subprocess.STDOUT,env=env,**spawn_options())
            job=own(process);self.ledger.add(process)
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
