"""Scoped application routing through a serial owned supervisor; opt-in only."""
import threading
from .provider_client import LlamaCppClient,ResponseView

class ScopedCloser:
    def __init__(self,owner):self.owner=owner
    def close(self):
        self.owner.cancelled.set()
        with self.owner.active_lock:
            if self.owner.active:self.owner.active.close()
        self.owner.ollama._client.close()

class ManagedClient:
    def __init__(self,supervisor,config,ollama,timeout,client_kwargs=None,client_class=None):
        self.supervisor,self.config,self.ollama,self.timeout=supervisor,config,ollama,timeout
        self.client_kwargs=client_kwargs or {};self.cancelled=threading.Event();self.active_lock=threading.Lock();self.active=None
        self.client_class=client_class
        self._client=ScopedCloser(self)
    def __enter__(self):self.ollama.__enter__();return self
    def __exit__(self,*args):
        self._client.close();return self.ollama.__exit__(*args)
    def check(self):
        if self.cancelled.is_set():raise TimeoutError('Scoped backend request cancelled')
    def _call(self,kwargs):
        options=kwargs.get('options') or {};context=options.get('num_ctx',self.config.get('default_context',32468));draft=options.get('draft_num_predict',self.config.get('default_draft',3))
        with self.supervisor.lease(context,draft,self.check) as descriptor:
            self.check()
            with (self.client_class or LlamaCppClient)(descriptor['url'],descriptor,timeout=self.timeout,**self.client_kwargs) as client:
                with self.active_lock:self.active=client
                try:
                    if kwargs.get('stream'):
                        stream=client.chat(**kwargs)
                        try:
                            for response in stream:self.check();yield response
                        finally:stream.close()
                    else:yield client.chat(**kwargs)
                finally:
                    with self.active_lock:self.active=None
    def chat(self,**kwargs):
        if kwargs.get('stream'):return self._call(kwargs)
        iterator=self._call(kwargs)
        try:return next(iterator)
        finally:iterator.close()
    def embed(self,*args,**kwargs):
        if kwargs.get('keep_alive') not in (None,0):raise ValueError('Embedding route cannot keep a second GPU model resident')
        with self.supervisor.embedding_lease(self.check):
            self.check();return self.ollama.embed(*args,**{**kwargs,'keep_alive':0})
    def show(self,model):
        alias=self.config['profiles']['production_v5']['alias']
        if model not in (alias,alias+':latest'):raise ValueError('Unknown configured llama model')
        if not self.config.get('feature_smoke_verified'):raise ValueError('Backend feature metadata not verified')
        return ResponseView({'details':{'family':'gemma4'},'capabilities':['completion','tools','thinking','vision'],
                             'thinking':{'values':[False,True],'default':True},'modelinfo':{'llamacpp.context':131072},'parameters':''})
    def generate(self,**kwargs):raise ValueError('Raw generate is not enabled for this optional provider')
