"""Scoped chat and embedding requests through owned local runtimes."""
import threading
import math
import httpx
from .provider_client import LlamaCppClient,ResponseView
from .settings import chat_profile, context_window, effective_draft

class ScopedCloser:
    def __init__(self,owner):self.owner=owner
    def close(self):
        self.owner.cancelled.set()
        with self.owner.active_lock:
            if self.owner.active:self.owner.active.close()

class ManagedClient:
    def __init__(self,supervisor,config,timeout,client_kwargs=None,client_class=None):
        self.supervisor,self.config,self.timeout=supervisor,config,timeout
        self.client_kwargs=client_kwargs or {};self.cancelled=threading.Event();self.active_lock=threading.Lock();self.active=None
        self.client_class=client_class
        self._client=ScopedCloser(self)
    def __enter__(self):return self
    def __exit__(self,*args):self._client.close()
    def check(self):
        if self.cancelled.is_set():raise TimeoutError('Scoped backend request cancelled')
    def _call(self,kwargs):
        options={**self.config.get('generation',{}),**(kwargs.get('options') or {})};context=options.get('num_ctx',self.config.get('default_context',32768));draft=options.get('draft_num_predict',effective_draft(self.config))
        if type(context) is not int or not 512<=context<=1048576:raise ValueError('Contexto inválido.')
        # Internal helpers with smaller budgets share the configured allocation.
        # Reallocating here unloads/reloads the GGUF on every helper invocation.
        context=context_window(self.config) if 'default_context' in self.config else context
        # Same for speculation: the draft count is part of the server's launch
        # key, so a per-request "draft off" (safe-mode retries, summaries, tool
        # creation) restarted llama-server, and again on the next normal request.
        # Speculative decoding does not change what is sampled; keep the drafter.
        if 'default_context' in self.config:draft=effective_draft(self.config)
        kwargs={**kwargs,'options':{**options,'num_ctx':context,'draft_num_predict':draft}}
        kwargs['model']=chat_profile(self.config)['alias'] if self.config.get('profiles') else kwargs['model']
        with self.supervisor.lease(context,draft,self.check) as descriptor:
            self.check()
            self._swap_prompt_snapshot(descriptor)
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
    def _swap_prompt_snapshot(self,descriptor):
        """Save the previous conversation's KV and restore this one's (prompt_cache.py)."""
        if 'runner_pid' not in descriptor or not self.config.get('profiles'):return
        from tools import execution_control
        from .prompt_cache import shared, fingerprint
        # The measuring client wraps each request in its own scope; the turn's
        # conversation/agent info lives on an ancestor control.
        control,info=execution_control.current(),None
        while control is not None and not info:
            info=getattr(control,'info',None);control=getattr(control,'parent',None)
        shared(self.config).before_request(descriptor['url'],fingerprint(self.config,descriptor),
                                           descriptor['runner_pid'],info)
    def chat(self,**kwargs):
        if kwargs.get('stream'):return self._call(kwargs)
        iterator=self._call(kwargs)
        try:return next(iterator)
        finally:iterator.close()
    def embed(self,model,input,**kwargs):
        if kwargs:raise ValueError('Unsupported embedding arguments: '+', '.join(kwargs))
        config=self.config['embedding']
        from tools.model_config import EMBED_MODEL
        if model not in (EMBED_MODEL,config['alias'],config['alias']+':latest'):raise ValueError('Unknown embedding model')
        inputs=[input] if isinstance(input,str) else input
        if not isinstance(inputs,list) or not inputs or not all(isinstance(s,str) and s for s in inputs):
            raise ValueError('Embedding input must contain nonempty strings')
        from .factory import embedding_supervisor
        with embedding_supervisor().lease(config.get('context',2048),0,self.check) as descriptor:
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
        p=chat_profile(self.config);values=p.get('thinking_values',[False])
        caps=['completion','tools']+(['thinking'] if any(values) else [])+(['vision'] if self.config.get('projector') else [])
        return ResponseView({'details':{'family':p.get('architecture','unknown')},'capabilities':caps,
                             'thinking':{'values':values,'default':p.get('thinking_default',True in values)},'modelinfo':{'llamacpp.context':context_window(self.config)},'parameters':''})
    def generate(self,**kwargs):raise ValueError('Use chat() para gerar com o template do modelo.')
