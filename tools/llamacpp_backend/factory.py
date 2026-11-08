"""Lazy opt-in backend factory; importing this module starts no process."""
import atexit,hashlib,json,os,threading,weakref
from pathlib import Path
from .managed_client import ManagedClient
from .runtime_supervisor import RuntimeSupervisor,WindowsRuntimeDriver
from . import transition as t
_lock=threading.Lock();_manager=None;_config=None;_clients=weakref.WeakSet()

def transport(config):
    value=config.get('transport','native')
    if value not in ('native','raw'):raise ValueError('Unknown llama.cpp transport')
    if value=='raw':
        for key in ('raw_transport_opt_in','raw_feature_smoke_verified','raw_json_thinking_opt_in'):
            if config.get(key) is not True:raise ValueError('RAW requires explicit verified configuration: '+key)
        if config.get('raw_input_wire','native')!='native':raise ValueError('Application RAW input must use native SDK message grouping')
        if __package__:
            from .raw_json_grammar import COMPILER,COMPILER_SHA
            from .raw_gemma_render import RawRenderer
        else:
            from .raw_json_grammar import COMPILER,COMPILER_SHA
            from .raw_gemma_render import RawRenderer
        with COMPILER.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
        if digest!=COMPILER_SHA:raise ValueError('RAW compiler hash mismatch')
        RawRenderer()  # Verify bundled template before any supervisor/network use.
    return value
def configuration():
    global _config
    with _lock:
        if _config is None:
            value=os.environ.get('VERNA_LLAMACPP_CONFIG','').strip()
            if not value:raise ValueError('VERNA_LLAMACPP_CONFIG is required for the optional llama.cpp provider')
            config=json.loads(Path(value).read_text(encoding='utf-8'))
            if not config.get('feature_smoke_verified') or config.get('host')!='127.0.0.1':raise ValueError('Unverified/nonlocal runtime configuration')
            if config['profiles']['production_v5'].get('adapter'):raise ValueError('Candidate adapters are not enabled in the application provider')
            transport(config)
            _config=config
            t.ROOT=Path(config['artifact_workspace'])
        return _config
def supervisor():
    global _manager
    config=configuration()
    with _lock:
        if _manager is None:_manager=RuntimeSupervisor(WindowsRuntimeDriver(config,root=config['runtime_logs_root']))
        return _manager
def create_client(ollama,timeout,client_kwargs=None):
    config=configuration();selected=transport(config)
    client_class=ManagedClient
    if selected=='raw':
        if __package__:from .raw_provider_client import RawManagedClient
        else:from .raw_provider_client import RawManagedClient
        client_class=RawManagedClient
    client=client_class(supervisor(),config,ollama,timeout,client_kwargs)
    _clients.add(client);return client
def metadata(model):
    config=configuration();alias=config['profiles']['production_v5']['alias']
    if model not in (alias,alias+':latest'):raise ValueError('Model is not configured for the optional llama backend')
    return {'thinking_values':[False,True],'provider':'llamacpp','model':alias,'transport':transport(config),'production_approved':False}
def shutdown():
    for client in list(_clients):client._client.close()
    with _lock:
        if _manager is not None:_manager.close()
atexit.register(shutdown)
