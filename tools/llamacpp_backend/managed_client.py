"""Scoped application routing through a serial owned supervisor; opt-in only."""
import threading
import math
import httpx
from .provider_client import LlamaCppClient,ResponseView

class ScopedCloser:
    def __init__(self,owner):self.owner=owner
    def close(self):
        self.owner.cancelled.set()
        with self.owner.active_lock:
            if self.owner.active:self.owner.active.close()
        if self.owner.ollama is not None:self.owner.ollama._client.close()

class ManagedClient:
    def __init__(self,supervisor,config,ollama,timeout,client_kwargs=None,client_class=None):
        self.supervisor,self.config,self.ollama,self.timeout=supervisor,config,ollama,timeout
        self.client_kwargs=client_kwargs or {};self.cancelled=threading.Event();self.active_lock=threading.Lock();self.active=None
        self.client_class=client_class
        self._client=ScopedCloser(self)
    def __enter__(self):
        if self.ollama is not None:self.ollama.__enter__()
        return self
    def __exit__(self,*args):
        self._client.close()
        if self.ollama is not None:return self.ollama.__exit__(*args)
    def check(self):
        if self.cancelled.is_set():raise TimeoutError('Scoped backend request cancelled')
    def _call(self,kwargs):
        options=kwargs.get('options') or {};context=options.get('num_ctx',self.config.get('default_context',32468));draft=options.get('draft_num_predict',self.config.get('default_draft',3))
        context=min(context,self.config.get('default_context',context))
        if not self.config.get('draft'):draft=0
        kwargs={**kwargs,'options':{**options,'num_ctx':context,'draft_num_predict':draft}}
        kwargs['model']=self.config['profiles']['production_v5']['alias'] if self.config.get('profiles') else kwargs['model']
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
    def embed(self,model,input,**kwargs):
        if kwargs:raise ValueError('Unsupported embedding arguments: '+', '.join(kwargs))
        config=self.config['embedding']
        if model not in (config['alias'],config['alias']+':latest'):raise ValueError('Unknown embedding model')
        inputs=[input] if isinstance(input,str) else input
        if not isinstance(inputs,list) or not inputs or not all(isinstance(s,str) and s for s in inputs):
            raise ValueError('Embedding input must contain nonempty strings')
        from .factory import embedding_supervisor
        with embedding_supervisor().lease(2048,0,self.check) as descriptor:
            with httpx.Client(base_url=descriptor['url'],timeout=self.timeout,**self.client_kwargs) as client:
                with self.active_lock:self.active=client
                try:
                    self.check()
                    response=client.post('/v1/embeddings',json={'model':config['alias'],'input':inputs})
                    response.raise_for_status();body=response.json()
                    rows=sorted(body['data'],key=lambda row:row['index'])
                    vectors=[row['embedding'] for row in rows]
                    if ([r['index'] for r in rows]!=list(range(len(inputs))) or
                            any(not v or not all(isinstance(n,(int,float)) and math.isfinite(n) for n in v) for v in vectors)):
                        raise ValueError('Invalid embedding response')
                    self.check()
                    return ResponseView({'model':model,'embeddings':vectors,
                        'prompt_eval_count':(body.get('usage') or {}).get('prompt_tokens')})
                finally:
                    with self.active_lock:self.active=None
    def show(self,model):
        alias=self.config['profiles']['production_v5']['alias']
        if not self.config.get('feature_smoke_verified'):raise ValueError('Backend feature metadata not verified')
        p=self.config['profiles']['production_v5'];values=p.get('thinking_values',[False,True])
        caps=['completion','tools']+(['thinking'] if True in values else [])+(['vision'] if self.config.get('projector') else [])
        return ResponseView({'details':{'family':p.get('architecture','unknown')},'capabilities':caps,
                             'thinking':{'values':values,'default':True in values},'modelinfo':{'llamacpp.context':self.config.get('default_context',32768)},'parameters':''})
    def generate(self,**kwargs):raise ValueError('Raw generate is not enabled for this optional provider')
