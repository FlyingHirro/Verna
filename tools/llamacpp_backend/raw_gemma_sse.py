"""Staged native /completion SSE adapter. Raw terminal stop=true, not OAI DONE."""
import json
from .raw_gemma_parser import GemmaStream,RawProtocolError

def raw_events(lines):
    data=[]
    for line in lines:
        if isinstance(line,bytes):
            try:line=line.decode('utf-8',errors='strict')
            except UnicodeError as exc:raise RawProtocolError('Invalid SSE UTF8') from exc
        if not isinstance(line,str):raise RawProtocolError('Invalid SSE line')
        if line=='':
            if not data:continue
            payload='\n'.join(data);data=[]
            if payload=='[DONE]':raise RawProtocolError('Unexpected OpenAI DONE on raw route')
            try:event=json.loads(payload)
            except ValueError as exc:raise RawProtocolError('Malformed raw SSE JSON') from exc
            if not isinstance(event,dict):raise RawProtocolError('SSE event must be an object')
            yield event
        elif line.startswith('data:'):data.append(line[5:].lstrip(' '))
        elif line.startswith(':') or line.startswith(('event:','id:','retry:')):continue
        else:raise RawProtocolError('Unexpected SSE framing')
    if data:raise RawProtocolError('Unfinished SSE event')

def raw_verna_chunks(events,model,tools,*,thinking=False,after_tool=False,call_prefix='raw',compat_repairs=False,final_schema=None):
    if final_schema is not None and tools:raise RawProtocolError('JSON transport cannot expose native tools')
    parser=GemmaStream(tools,thinking=thinking,after_tool=after_tool,call_prefix=call_prefix,compat_repairs=compat_repairs,final_json=final_schema is not None)
    calls=[];terminal=None;slot=None;json_text=[]
    try:
        for event in events:
            if terminal is not None:raise RawProtocolError('Data after raw terminal event')
            if event.get('error'):raise RawProtocolError(str(event['error']))
            if event.get('index',0)!=0:raise RawProtocolError('Unexpected parallel completion')
            if 'model' in event and event['model']!=model:raise RawProtocolError('Response model mismatch')
            if 'id_slot' in event:
                incoming=event['id_slot']
                if type(incoming) is not int or incoming < -1:raise RawProtocolError('Invalid response slot')
                # Pinned partial responses use the unspecified sentinel -1;
                # the final response binds the actual owned slot.
                if incoming == -1:
                    if event.get('stop'):raise RawProtocolError('Terminal slot is unspecified')
                else:
                    if slot is not None and slot!=incoming:raise RawProtocolError('Response slot changed')
                    slot=incoming
            if type(event.get('stop')) is not bool:raise RawProtocolError('Missing boolean raw stop flag')
            content=event.get('content','')
            if not isinstance(content,str):raise RawProtocolError('Invalid raw content')
            if event['stop'] and (event.get('truncated') or event.get('stop_type') not in ('word','eos')):raise RawProtocolError('Incomplete generation; no calls released')
            parsed=parser.feed(content)
            if event['stop']:parsed+=parser.finish();terminal=event
            for item in parsed:
                if item['type']=='tool_call':calls.append({'id':item['id'],'type':'function','function':{'name':item['name'],'arguments':item['arguments']},'repair_applied':item['repair_applied']})
                else:
                    if item['type']=='content':json_text.append(item['text'])
                    yield {'model':model,'done':False,'message':{'role':'assistant','thinking' if item['type']=='thinking' else 'content':item['text']}}
        if terminal is None:raise RawProtocolError('EOF without raw terminal event; no calls released')
        if final_schema is not None:
            if thinking and not parser.json_started:raise RawProtocolError('JSON grammar channel-close trigger was not observed')
            from .raw_json_grammar import validate_final_json
            validate_final_json(''.join(json_text),final_schema)
        final={'model':model,'done':True,'done_reason':'stop','message':{'role':'assistant','content':''},'prompt_eval_count':terminal.get('tokens_evaluated'),'eval_count':terminal.get('tokens_predicted')}
        if calls:final['message']['tool_calls']=calls
        yield final
    finally:parser.cancel()

def normalized_raw_http_stream(response,model,tools,**kwargs):
    try:
        response.raise_for_status()
        yield from raw_verna_chunks(raw_events(response.iter_lines()),model,tools,**kwargs)
    finally:response.close()
