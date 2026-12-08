"""Strict OpenAI SSE normalization for Verna; no tool dispatch or network calls."""
import base64,copy,json
import httpx

class StreamProtocolError(ValueError):pass


class ToolCallTruncated(StreamProtocolError):
    """The output limit cut a tool call before its arguments were complete. Not a transport
    fault: the other transport hits the same limit, so the model must send a smaller call."""
    def __init__(self,tokens=None):
        self.tokens=tokens
        super().__init__('Tool call cut off at the output limit'+(f' ({tokens} tokens)' if tokens else '')
                         +'; no calls released')

def raise_http_error(response):
    """Include the local server's actual diagnostic instead of only HTTP 400."""
    if response.is_error:
        response.read()
        try:
            body=response.json()
            detail=body.get('error',body.get('message',body))
            if isinstance(detail,dict):detail=detail.get('message',detail)
        except (ValueError,TypeError,AttributeError):detail=response.text
        raise httpx.HTTPStatusError(f'llama.cpp HTTP {response.status_code}: {str(detail)[:2400]}',
                                   request=response.request,response=response)
    response.raise_for_status()

def timing_metadata(body):
    timings = body.get('timings') or {}
    result = {}
    for source, target in [('prompt_ms', 'prompt_eval_duration'), ('predicted_ms', 'eval_duration')]:
        value = timings.get(source)
        if isinstance(value, (int, float)) and value >= 0:
            result[target] = round(value * 1_000_000)
    for source, target in [('cache_n', 'prompt_cached_tokens'), ('prompt_n', 'prompt_processed_tokens')]:
        value = timings.get(source)
        if type(value) is int and value >= 0:
            result[target] = value
    cached = ((body.get('usage') or {}).get('prompt_tokens_details') or {}).get('cached_tokens')
    if 'prompt_cached_tokens' not in result and type(cached) is int and cached >= 0:
        result['prompt_cached_tokens'] = cached
    return result

def live_progress(event):
    """Running counts from llama-server's per-token timings, or None."""
    timings=event.get('timings') or {}
    counts=[timings.get(k) for k in ('cache_n','prompt_n','predicted_n')]
    if not all(type(v) is int and v>=0 for v in counts):return None
    progress={'prompt_tokens':counts[0]+counts[1],'generated_tokens':counts[2]}
    rate=timings.get('predicted_per_second')
    if isinstance(rate,(int,float)) and rate>0:progress['tokens_per_second']=rate
    return progress

def messages_to_openai(messages):
    out=[];pending=[]
    for turn,original in enumerate(messages):
        message=copy.deepcopy(original)
        thinking=message.pop('thinking',None)
        if thinking:message['reasoning_content']=thinking
        images=message.pop('images',[])
        if images:
            content=message.get('content','')
            if not isinstance(content,str):raise StreamProtocolError('Image input requires normalized text content')
            parts=[{'type':'text','text':content}]
            for image in images:
                if isinstance(image,bytes):encoded=base64.b64encode(image).decode('ascii')
                elif isinstance(image,str):
                    try:base64.b64decode(image,validate=True)
                    except Exception as exc:raise StreamProtocolError('Image must already be normalized base64') from exc
                    encoded=image
                else:raise StreamProtocolError('Unsupported image container')
                parts.append({'type':'image_url','image_url':{'url':'data:image/png;base64,'+encoded}})
            message['content']=parts
        for index,call in enumerate(message.get('tool_calls',[])):
            if not call.get('id'):call['id']=f'verna-history-{turn}-{index}'
            call.setdefault('type','function')
            args=call['function'].get('arguments')
            if isinstance(args,dict):call['function']['arguments']=json.dumps(args,ensure_ascii=False,separators=(',',':'))
            elif isinstance(args,str):
                if not isinstance(json.loads(args),dict):raise StreamProtocolError('Tool arguments must be an object')
            else:raise StreamProtocolError('Tool arguments missing or invalid')
            pending.append((call['id'],call['function']['name']))
        if message.get('role')=='tool':
            name=message.pop('tool_name',None) or message.get('name')
            identity=message.get('tool_call_id')
            matches=[(i,item) for i,item in enumerate(pending) if item[0]==identity] if identity else [(i,item) for i,item in enumerate(pending) if item[1]==name]
            if not matches:raise StreamProtocolError('Tool result has no matching preceding call')
            index,(identity,called_name)=matches[0]
            if name and name!=called_name:raise StreamProtocolError('Tool result name and identity disagree')
            pending.pop(index);message['tool_call_id']=identity
        out.append(message)
    return out

def sse_json(lines):
    """Consume complete UTF8 lines from HTTPX iter_lines; join multi-data SSE."""
    data=[];ended=False
    for line in lines:
        if isinstance(line,bytes):line=line.decode('utf-8',errors='strict')
        if line=='':
            if not data:continue
            payload='\n'.join(data);data=[]
            if payload=='[DONE]':ended=True;break
            try:yield json.loads(payload)
            except (ValueError,TypeError) as exc:raise StreamProtocolError('Invalid SSE JSON') from exc
        elif line.startswith('data:'):data.append(line[5:].lstrip(' '))
        elif line.startswith(':') or line.startswith(('event:','id:','retry:')):continue
        else:raise StreamProtocolError('Unexpected SSE framing')
    if data:raise StreamProtocolError('SSE ended in an unfinished event')
    if not ended:raise StreamProtocolError('SSE ended without DONE marker')

def verna_chunks(events,model):
    """Emit reasoning/text immediately; release complete validated calls once."""
    calls={};finished=False;usage={};final=None;timings={}
    for event in events:
        timings.update(timing_metadata(event))
        if event.get('error'):raise StreamProtocolError(str(event['error']))
        if event.get('usage'):usage=event['usage']
        choices=event.get('choices',[])
        if not choices:continue
        if len(choices)!=1 or choices[0].get('index',0)!=0:raise StreamProtocolError('Only one completion choice is supported')
        choice=choices[0];delta=choice.get('delta') or {}
        if finished and delta:raise StreamProtocolError('Payload after finish marker')
        for call in delta.get('tool_calls') or []:
            index=call.get('index')
            if type(index) is not int or index<0:raise StreamProtocolError('Tool-call index missing')
            # Fragments are joined once at the finish marker: += on a dict value
            # copies the whole string per token (quadratic for large file writes).
            slot=calls.setdefault(index,{'id':None,'name':'','arguments':[]})
            if call.get('id'):
                if slot['id'] and slot['id']!=call['id']:raise StreamProtocolError('Tool-call identity changed')
                slot['id']=call['id']
            function=call.get('function') or {}
            slot['name']+=function.get('name') or ''
            args=function.get('arguments')
            if args is not None:
                if not isinstance(args,str):raise StreamProtocolError('SSE arguments must be string fragments')
                slot['arguments'].append(args)
        message={'role':'assistant','content':delta.get('content') or ''}
        reasoning=delta.get('reasoning_content') or delta.get('reasoning')
        if reasoning:message['thinking']=reasoning
        if message['content'] or reasoning:
            chunk={'model':model,'done':False,'message':message}
            progress=live_progress(event)
            if progress:chunk['progress']=progress
            yield chunk
        reason=choice.get('finish_reason')
        if reason is not None:
            if finished:raise StreamProtocolError('Duplicate finish marker')
            finished=True
            parsed=[]
            if reason not in ('stop','tool_calls','length'):raise StreamProtocolError('Unsupported finish reason: '+str(reason))
            for index,slot in sorted(calls.items()):
                if not slot['id'] or not slot['name']:raise StreamProtocolError('Incomplete tool identity')
                try:args=json.loads(''.join(slot['arguments']))
                except ValueError as exc:
                    if reason=='length':raise ToolCallTruncated(usage.get('completion_tokens')) from exc
                    raise StreamProtocolError('Incomplete/malformed tool JSON; no calls released') from exc
                if not isinstance(args,dict):raise StreamProtocolError('Tool arguments are not an object')
                parsed.append({'id':slot['id'],'type':'function','function':{'name':slot['name'],'arguments':args}})
            if parsed and reason!='tool_calls':raise StreamProtocolError('Calls ended without tool_calls finish; no calls released')
            if reason=='tool_calls' and not parsed:raise StreamProtocolError('Tool finish without calls')
            final={'model':model,'done':True,'done_reason':'stop' if reason=='tool_calls' else reason,
                   'message':{'role':'assistant','content':''}}
            if parsed:final['message']['tool_calls']=parsed
    if not finished or final is None:raise StreamProtocolError('Missing completion finish marker')
    final.update(prompt_eval_count=usage.get('prompt_tokens'),eval_count=usage.get('completion_tokens'))
    final.update(timings)
    yield final

def normalized_http_stream(response,model):
    """Closing generator/cancellation closes the underlying response promptly."""
    try:
        raise_http_error(response)
        yield from verna_chunks(sse_json(response.iter_lines()),model)
    finally:response.close()
