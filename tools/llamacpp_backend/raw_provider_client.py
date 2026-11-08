"""Staged explicit RAW client; installed provider/defaults remain untouched."""
import copy,uuid
from .provider_client import LlamaCppClient,ResponseView
from .managed_client import ManagedClient
from .raw_gemma_render import RawRenderer
from .raw_gemma_sse import normalized_raw_http_stream
from .raw_json_grammar import grammar_options,schema_for_format

class RawLlamaCppClient(LlamaCppClient):
    def __init__(self,*args,input_wire='native',compat_repairs=False,json_thinking_opt_in=False,**kwargs):
        if input_wire not in ('native','ollama_openai'):raise ValueError('Unsupported explicit input wire')
        if type(compat_repairs) is not bool:raise ValueError('Repair mode requires explicit boolean')
        if type(json_thinking_opt_in) is not bool:raise ValueError('JSON thinking opt-in requires boolean')
        super().__init__(*args,**kwargs)
        self.renderer=RawRenderer();self.input_wire=input_wire;self.compat_repairs=compat_repairs
        self.json_thinking_opt_in=json_thinking_opt_in
    def build_request(self,*,media_marker=None,**kwargs):
        # Retain existing exact context/draft/option/alias validation.
        options=copy.deepcopy(kwargs.get('options') or {})
        options.setdefault('top_k',64)
        chat=super().build_request(**{**kwargs,'options':options})
        thinking=chat['chat_template_kwargs']['enable_thinking']
        packet=self.renderer.render(chat['messages'],chat.get('tools',[]),thinking=thinking,media_marker=media_marker,input_wire=self.input_wire)
        excluded={'model','messages','tools','chat_template_kwargs','max_tokens','stream','stream_options','response_format'}
        body={k:v for k,v in chat.items() if k not in excluded}
        body.update(prompt=packet['prompt'],n_predict=chat['max_tokens'],stream=True,cache_prompt=True)
        if 'response_format' in chat:
            if thinking and not self.json_thinking_opt_in:raise ValueError('Constrained JSON thinking requires explicit audited opt-in')
            fmt=chat['response_format']
            if chat.get('tools'):raise ValueError('Constrained JSON plus RAW tool calls is not verified')
            schema=schema_for_format('json' if fmt['type']=='json_object' else fmt['json_schema']['schema'])
            body.update(grammar_options(schema,thinking))
        return body
    def chat(self,**kwargs):
        # Validate requests before any network or model operation.
        self.build_request(**kwargs,media_marker='<__media_PREFLIGHT__>')
        def iterate():
            response=self._client.get('props');response.raise_for_status();props=response.json()
            if props.get('model_alias')!=self.runtime['server_alias']:raise ValueError('Runtime identity changed')
            body=self.build_request(**kwargs,media_marker=props.get('media_marker'))
            request=self._client.build_request('POST','completion',json=body)
            response=self._client.send(request,stream=True)
            stream=normalized_raw_http_stream(response,self.runtime['server_alias'],kwargs.get('tools') or [],
                    thinking=self.runtime['thinking_default'] if kwargs.get('think') is None else kwargs['think'],
                    after_tool=bool(kwargs.get('messages') and kwargs['messages'][-1].get('role')=='tool'),
                    call_prefix='raw-'+uuid.uuid4().hex,compat_repairs=self.compat_repairs,
                    final_schema=schema_for_format(kwargs['format']) if kwargs.get('format') not in (None,'') else None)
            try:
                for chunk in stream:
                    chunk['model']=kwargs['model'];yield ResponseView(chunk)
            finally:stream.close()
        if kwargs.get('stream'):return iterate()
        chunks=iterate();result=None;content=[];thought=[]
        try:
            for chunk in chunks:
                data=chunk.model_dump();content.append(data['message'].get('content',''));thought.append(data['message'].get('thinking',''))
                if data.get('done'):result=data
        finally:chunks.close()
        if result is None:raise ValueError('Missing RAW terminal completion')
        result['message']['content']=''.join(content)
        if any(thought):result['message']['thinking']=''.join(thought)
        return ResponseView(result)
    def show(self,model):
        if not self.runtime.get('raw_feature_smoke_verified'):raise ValueError('RAW capability metadata is not yet verified')
        return super().show(model)

class RawManagedClient(ManagedClient):
    def __init__(self,supervisor,config,ollama,timeout,client_kwargs=None):
        if config.get('raw_transport_opt_in') is not True:raise ValueError('RAW transport requires explicit configuration')
        kwargs={**(client_kwargs or {}),'input_wire':config.get('raw_input_wire','native'),'compat_repairs':config.get('raw_compat_repairs',False),'json_thinking_opt_in':config.get('raw_json_thinking_opt_in',False)}
        super().__init__(supervisor,config,ollama,timeout,client_kwargs=kwargs,client_class=RawLlamaCppClient)
    def show(self,model):
        if not self.config.get('raw_feature_smoke_verified'):raise ValueError('RAW feature metadata requires its own audited smoke')
        return super().show(model)
