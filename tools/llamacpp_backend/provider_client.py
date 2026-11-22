"""Native llama.cpp chat transport, with separate reasoning and validated calls."""
import copy,json
from urllib.parse import urlsplit
import httpx
from .openai_stream import messages_to_openai,normalized_http_stream,StreamProtocolError,timing_metadata,raise_http_error

def native_tool_schemas(tools):
    """Keep object properties visible to llama.cpp's native tool grammar.

    Object schemas combining properties with anyOf/oneOf can generate empty
    parameter lists in Qwen's native XML tool format. Send the common object
    shape; VernaCore still validates every call against the original schema,
    including action-specific requirements, before dispatch.
    """
    def simplify(value):
        if isinstance(value,list):return [simplify(item) for item in value]
        if not isinstance(value,dict):return value
        return {key:simplify(item) for key,item in value.items()
                if not (key in {'anyOf','oneOf'} and 'properties' in value)}
    result=copy.deepcopy(tools)
    for tool in result:
        function=tool.get('function',{})
        if 'parameters' in function:function['parameters']=simplify(function['parameters'])
    return result

class ResponseView:
    def __init__(self,value=None,**fields):self._value=fields if value is None else value
    def model_dump(self,exclude_none=False):
        def clean(v):
            if isinstance(v,dict):return {k:clean(x) for k,x in v.items() if not exclude_none or x is not None}
            if isinstance(v,list):return [clean(x) for x in v]
            return v
        return clean(copy.deepcopy(self._value))
    def __getattr__(self,name):
        value=self._value.get(name)
        return ResponseView(value) if isinstance(value,dict) else value

def normalize_complete(response,model):
    choices=response.get('choices') or []
    if len(choices)!=1:raise StreamProtocolError('Expected exactly one completion choice')
    choice=choices[0];message=choice.get('message') or {};reason=choice.get('finish_reason')
    if reason not in ('stop','tool_calls','length'):raise StreamProtocolError('Missing or unsupported finish reason')
    result={'role':'assistant','content':message.get('content') or ''}
    reasoning=message.get('reasoning_content') or message.get('reasoning')
    if reasoning:result['thinking']=reasoning
    calls=[]
    for call in message.get('tool_calls') or []:
        function=call.get('function') or {};arguments=function.get('arguments')
        if isinstance(arguments,str):arguments=json.loads(arguments)
        if not call.get('id') or not function.get('name') or not isinstance(arguments,dict):raise StreamProtocolError('Invalid complete tool call')
        calls.append({'id':call['id'],'type':'function','function':{'name':function['name'],'arguments':arguments}})
    if calls and reason!='tool_calls':raise StreamProtocolError('Calls cannot be released after incomplete/non-tool finish')
    if reason=='tool_calls' and not calls:raise StreamProtocolError('Tool finish without calls')
    if calls:result['tool_calls']=calls
    usage=response.get('usage') or {}
    return ResponseView({'model':model,'done':True,'done_reason':'stop' if reason=='tool_calls' else reason,'message':result,
                         'prompt_eval_count':usage.get('prompt_tokens'),'eval_count':usage.get('completion_tokens'), **timing_metadata(response)})

class LlamaCppClient:
    """Runtime descriptor must come from a validated, exactly matching launcher."""
    def __init__(self,url,runtime,timeout=120,**kwargs):
        parsed=urlsplit(url)
        if parsed.scheme!='http' or parsed.hostname not in ('localhost','127.0.0.1','::1'):raise ValueError('Expected local HTTP llama-server')
        self.runtime=copy.deepcopy(runtime)
        self._client=httpx.Client(base_url=url.rstrip('/')+'/',timeout=timeout,**kwargs)
    def __enter__(self):self._client.__enter__();return self
    def __exit__(self,*args):return self._client.__exit__(*args)
    def close(self):self._client.close()
    def build_request(self,model,messages,tools=None,think=None,options=None,stream=False,format=None,**extra):
        if extra:raise ValueError('Unsupported provider arguments: '+', '.join(sorted(extra)))
        if model not in self.runtime['aliases']:raise ValueError('Model alias is not bound to this validated runtime')
        opts=dict(options or {})
        thinking_budget=opts.pop('thinking_budget',-1)
        if type(thinking_budget) is not int or not -1<=thinking_budget<=131072:
            raise ValueError('Limite de pensamento inválido.')
        requested_context=opts.pop('num_ctx',self.runtime['context'])
        if requested_context!=self.runtime['context']:raise ValueError('Requested context requires an exact matching runtime; refusing silent change')
        requested_draft=opts.pop('draft_num_predict',self.runtime['draft_tokens'])
        if requested_draft!=self.runtime['draft_tokens']:raise ValueError('Requested draft count requires a matching runtime; per-request overrides are disabled in this runner')
        if think is None:think=self.runtime['thinking_default']
        values=self.runtime.get('thinking_values',[False,True])
        if think is True and 'medium' in values:think='medium'
        if type(think) not in (bool,str) or think not in values:raise ValueError('Unsupported thinking value for this model: '+str(think))
        converted=messages_to_openai(messages)
        if not any(m.get('role')=='system' for m in converted) and self.runtime.get('system'):
            converted.insert(0,{'role':'system','content':self.runtime['system']})
        body={'model':self.runtime['server_alias'],'messages':converted,'stream':bool(stream),
              'temperature':0.7,'max_tokens':4096,'top_k':40,'top_p':0.9,'min_p':0.0,
              'repeat_penalty':1.12,'repeat_last_n':128,
              'reasoning_format':'deepseek','cache_prompt':True}
        template_kwargs={}
        if self.runtime.get('thinking_toggle',True):template_kwargs['enable_thinking']=think is not False
        if isinstance(think,str):template_kwargs['reasoning_effort']=think
        if template_kwargs:body['chat_template_kwargs']=template_kwargs
        if not self.runtime.get('vision_verified',True) and any(m.get('images') for m in messages):
            raise ValueError('O modelo selecionado não tem projetor de visão configurado.')
        mapping={'num_predict':'max_tokens','temperature':'temperature','seed':'seed','top_k':'top_k','top_p':'top_p','min_p':'min_p',
                 'repeat_penalty':'repeat_penalty','repeat_last_n':'repeat_last_n','stop':'stop','presence_penalty':'presence_penalty',
                 'frequency_penalty':'frequency_penalty','num_keep':'n_keep','typical_p':'typical_p'}
        unknown=set(opts)-set(mapping)
        if unknown:raise ValueError('Unmapped generation options: '+', '.join(sorted(unknown)))
        for key,value in opts.items():body[mapping[key]]=value
        if type(body['max_tokens']) is not int or body['max_tokens']<=0:raise ValueError('A positive output budget is required')
        if think:
            # End the native thought channel before it consumes the entire output
            # budget. The server emits its real end tag; no fabricated reasoning.
            reserve=min(1024,max(1,body['max_tokens']//4))
            maximum=body['max_tokens']-reserve
            body['reasoning_budget_tokens']=maximum if thinking_budget==-1 else min(thinking_budget,maximum)
        if tools:body['tools']=native_tool_schemas(tools)
        if format=='json':body['response_format']={'type':'json_object'}
        elif isinstance(format,dict):body['response_format']={'type':'json_schema','json_schema':{'name':'verna_response','strict':True,'schema':copy.deepcopy(format)}}
        elif format not in (None,''):raise ValueError('Unsupported response format')
        if stream:
            body['stream_options']={'include_usage':True}
            # Per-chunk timings let the UI show context use and speed while a long thought runs.
            body['timings_per_token']=True
        return body
    def chat(self,**kwargs):
        body=self.build_request(**kwargs);model=kwargs['model']
        if body['stream']:
            def iterate():
                request=self._client.build_request('POST','v1/chat/completions',json=body)
                response=self._client.send(request,stream=True)
                for chunk in normalized_http_stream(response,model):
                    if chunk.get('done'):chunk['context_window']=self.runtime['context']
                    yield ResponseView(chunk)
            return iterate()
        response=self._client.post('v1/chat/completions',json=body);raise_http_error(response)
        result=normalize_complete(response.json(),model)
        result._value['context_window']=self.runtime['context']
        return result
    def show(self,model):
        if model not in self.runtime['aliases']:raise ValueError('Unknown local model alias')
        response=self._client.get('props');raise_http_error(response);props=response.json()
        if props.get('model_alias')!=self.runtime['server_alias']:raise ValueError('Runtime identity changed')
        caps=props.get('chat_template_caps') or {};capabilities=['completion']
        if caps.get('supports_tools'):capabilities.append('tools')
        if self.runtime.get('thinking_verified'):capabilities.append('thinking')
        if self.runtime.get('vision_verified'):capabilities.append('vision')
        return ResponseView({'details':{'family':self.runtime.get('family','unknown')},'capabilities':capabilities,'thinking':{'values':self.runtime.get('thinking_values',[False,True]),'default':self.runtime['thinking_default']},
                             'modelinfo':{'llamacpp.context':self.runtime['context']},'parameters':'','template':props.get('chat_template','')})
    def generate(self,**kwargs):raise ValueError('Use chat() para gerar com o template do modelo.')
