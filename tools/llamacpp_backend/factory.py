"""Lazy backend factory; importing this module starts no process."""
import atexit,copy,json,os,threading,weakref
from pathlib import Path
from .managed_client import ManagedClient
from .runtime_supervisor import RuntimeSupervisor,WindowsRuntimeDriver,EmbeddingRuntimeDriver
_lock=threading.Lock();_manager=None;_config=None;_clients=weakref.WeakSet()
_embedding_manager=None

def transport(config):
    value=config.get('transport','native')
    if value != 'native':raise ValueError('Only the native llama.cpp transport is supported')
    return value
def configuration():
    global _config
    with _lock:
        if _config is None:
            value=os.environ.get('VERNA_LLAMACPP_CONFIG','').strip()
            path=Path(value).expanduser() if value else Path(__file__).resolve().parents[2]/'.runtime/llamacpp.json'
            if not path.is_file():raise ValueError('Configure llama.cpp em .runtime/llamacpp.json ou VERNA_LLAMACPP_CONFIG: '+str(path))
            config=json.loads(path.read_text(encoding='utf-8'))
            if not config.get('feature_smoke_verified') or config.get('host')!='127.0.0.1':raise ValueError('Unverified/nonlocal runtime configuration')
            if config['profiles']['production_v5'].get('adapter'):raise ValueError('Candidate adapters are not enabled in the application provider')
            transport(config)
            p=config['profiles']['production_v5']
            if p.get('model'):
                from .model_library import metadata as inspect
                p.update(inspect(p['model']))
            _config=config
        return _config
def supervisor():
    global _manager
    config=configuration()
    with _lock:
        if _manager is None:_manager=RuntimeSupervisor(WindowsRuntimeDriver(config,root=config['runtime_logs_root']))
        return _manager
def create_client(ollama,timeout,client_kwargs=None):
    config=configuration()
    client=ManagedClient(supervisor(),config,ollama,timeout,client_kwargs)
    _clients.add(client);return client

def embedding_supervisor():
    global _embedding_manager
    config=configuration()
    with _lock:
        if _embedding_manager is None:
            _embedding_manager=RuntimeSupervisor(EmbeddingRuntimeDriver(config,
                root=Path(config['runtime_logs_root'])/'embeddings'))
        return _embedding_manager
def metadata(model):
    config=configuration();alias=config['profiles']['production_v5']['alias']
    return {'thinking_values':config['profiles']['production_v5'].get('thinking_values',[False,True]),
            'context':config.get('default_context',32768),'provider':'llamacpp','model':alias,'transport':transport(config)}

def select_model(path):
    """Validate a new runtime before saving; restore the old selection on failure."""
    global _manager,_config
    from .model_library import profile
    original=configuration();candidate=copy.deepcopy(original)
    selected=profile(candidate,path)
    if selected['model']==original['profiles']['production_v5']['model']:
        with supervisor().lease(original['default_context'],original.get('default_draft',0)):pass
        return metadata(None)
    candidate['models_directory']=str(Path(original.get('models_directory') or Path(original['profiles']['production_v5']['model']).parent).resolve())
    candidate['profiles']['production_v5']=selected
    candidate['default_context']=min(int(selected['context']),32768)
    candidate['default_draft']=0;candidate.pop('draft',None);candidate.pop('draft_sha256',None)
    companion=Path(path).with_name(Path(path).stem+'-mmproj.gguf')
    candidate.pop('projector',None);candidate.pop('projector_sha256',None)
    if companion.is_file():
        import hashlib
        candidate['projector']=str(companion)
        with companion.open('rb') as f:candidate['projector_sha256']=hashlib.file_digest(f,'sha256').hexdigest()
    with _lock:
        if any(not c.cancelled.is_set() for c in _clients):raise RuntimeError('Aguarde a geração terminar antes de trocar o modelo.')
        if _manager is not None:_manager.close()
        manager=RuntimeSupervisor(WindowsRuntimeDriver(candidate,root=candidate['runtime_logs_root']))
        try:
            with manager.lease(candidate['default_context'],0):pass
            config_path=Path(os.environ.get('VERNA_LLAMACPP_CONFIG','').strip() or Path(__file__).resolve().parents[2]/'.runtime/llamacpp.json')
            temporary=config_path.with_suffix('.tmp')
            temporary.write_text(json.dumps(candidate,indent=2),encoding='utf-8');temporary.replace(config_path)
        except BaseException:
            manager.close();_manager=None
            raise
        _manager=manager;_config=candidate
    return metadata(None)
def unload_model():
    """Release the owned chat runtime; retain selection for the next request."""
    global _manager
    with _lock:
        if any(not c.cancelled.is_set() for c in _clients):
            raise RuntimeError('Aguarde a geração terminar antes de descarregar o modelo.')
        if _manager is not None:
            _manager.close()
            _manager = None
    return {'unloaded': True}

def shutdown():
    for client in list(_clients):client._client.close()
    with _lock:
        if _manager is not None:_manager.close()
        if _embedding_manager is not None:_embedding_manager.close()
atexit.register(shutdown)
