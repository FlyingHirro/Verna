"""Staged strict Gemma argument/stream parser. No network, dispatch or repair."""
import codecs,json,math,re

Q='<|"|>'
class RawProtocolError(ValueError):pass

class Arguments:
    def __init__(self,text):self.text=text;self.i=0
    def ws(self):
        while self.i<len(self.text) and self.text[self.i].isspace():self.i+=1
    def take(self,s):
        self.ws()
        if self.text.startswith(s,self.i):self.i+=len(s);return True
        return False
    def value(self,depth=0):
        if depth>64:raise RawProtocolError('Argument nesting limit')
        self.ws();t=self.text
        if t.startswith(Q,self.i):
            self.i+=len(Q);end=t.find(Q,self.i)
            if end<0:raise RawProtocolError('Unclosed Gemma string')
            result=t[self.i:end];self.i=end+len(Q);return result
        if self.i<len(t) and t[self.i]=='"':
            try:value,end=json.JSONDecoder().raw_decode(t,self.i)
            except ValueError as exc:raise RawProtocolError('Invalid JSON string') from exc
            self.i=end;return value
        if self.i<len(t) and t[self.i]=="'":
            start=self.i+1;self.i=start;escaped=False
            while self.i<len(t):
                ch=t[self.i]
                if ch=="'" and not escaped:
                    result=t[start:self.i];self.i+=1;return result
                escaped=ch=='\\' and not escaped
                if ch!='\\':escaped=False
                self.i+=1
            raise RawProtocolError('Unclosed single-quoted string')
        if self.take('{'):
            result={}
            if self.take('}'):return result
            while True:
                self.ws()
                if self.i<len(t) and (t[self.i]=='"' or t.startswith(Q,self.i)):key=self.value(depth+1)
                else:
                    m=re.match(r'[A-Za-z_][A-Za-z0-9_.-]*',t[self.i:])
                    if not m:raise RawProtocolError('Invalid object key')
                    key=m.group();self.i+=len(key)
                if not isinstance(key,str) or key in result:raise RawProtocolError('Duplicate or non-string key')
                if not self.take(':'):raise RawProtocolError('Missing colon')
                result[key]=self.value(depth+1)
                if self.take('}'):return result
                if not self.take(','):raise RawProtocolError('Missing object separator')
        if self.take('['):
            result=[]
            if self.take(']'):return result
            while True:
                result.append(self.value(depth+1))
                if self.take(']'):return result
                if not self.take(','):raise RawProtocolError('Missing array separator')
        for literal,value in [('true',True),('false',False),('null',None)]:
            if self.take(literal):return value
        self.ws();m=re.match(r'-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?',t[self.i:])
        if not m:raise RawProtocolError('Invalid argument value')
        self.i+=len(m.group());value=json.loads(m.group())
        if isinstance(value,float) and not math.isfinite(value):raise RawProtocolError('Nonfinite number')
        return value
    def parse(self):
        result=self.value();self.ws()
        if self.i!=len(self.text) or not isinstance(result,dict):raise RawProtocolError('Arguments require one complete object')
        return result

def validate(value,schema):
    supported={'type','description','title','properties','required','additionalProperties','items','enum','default','$schema','anyOf'}
    if set(schema)-supported:raise RawProtocolError('Unsupported schema constraint')
    if 'anyOf' in schema:
        if 'type' in schema:raise RawProtocolError('Unsupported combined type and anyOf')
        branches=schema['anyOf']
        if not isinstance(branches,list) or not branches or any(not isinstance(b,dict) or set(b)!={'type'} for b in branches):raise RawProtocolError('Unsupported complex anyOf')
        types=[]
        for branch in branches:
            for kind in branch['type'] if isinstance(branch['type'],list) else [branch['type']]:
                if kind not in types:types.append(kind)
        schema={**schema,'type':types};schema.pop('anyOf')
    kind=schema.get('type');kinds=kind if isinstance(kind,list) else [kind] if kind else []
    checks={'object':lambda:isinstance(value,dict),'array':lambda:isinstance(value,list),'string':lambda:isinstance(value,str),'boolean':lambda:isinstance(value,bool),'null':lambda:value is None,'integer':lambda:type(value) is int,'number':lambda:type(value) in (int,float)}
    if kinds and (any(k not in checks for k in kinds) or not any(checks[k]() for k in kinds)):raise RawProtocolError('Schema type mismatch or unsupported type')
    if 'enum' in schema and not any(type(value) is type(x) and value==x for x in schema['enum']):raise RawProtocolError('Schema enum mismatch')
    if isinstance(value,dict):
        if any(k not in value for k in schema.get('required',[])):raise RawProtocolError('Missing required argument')
        props=schema.get('properties',{})
        for k,v in value.items():
            if k in props:validate(v,props[k])
            elif schema.get('additionalProperties') is False:raise RawProtocolError('Unexpected argument')
            elif isinstance(schema.get('additionalProperties'),dict):validate(v,schema['additionalProperties'])
    if isinstance(value,list) and isinstance(schema.get('items'),dict):
        for x in value:validate(x,schema['items'])

class GemmaStream:
    OPEN='<|channel>';CLOSE='<channel|>';TOOL='<|tool_call>';END='<tool_call|>'
    def __init__(self,tools,*,thinking=False,after_tool=False,call_prefix='raw',compat_repairs=False,final_json=False):
        self.tools={x['function']['name']:x['function'].get('parameters',{}) for x in tools}
        if len(self.tools)!=len(tools):raise RawProtocolError('Duplicate tool schema')
        self.thinking=thinking;self.state='thought' if thinking and after_tool else 'content'
        self.strip_name=False;self.trim_left=False;self.buf='';self.closed=False;self.index=0;self.prefix=call_prefix
        self.decoder=codecs.getincrementaldecoder('utf-8')('strict');self.bytes_used=False
        self.compat_repairs=compat_repairs
        self.final_json=final_json;self.json_started=final_json and not thinking
    def _call(self,payload):
        pattern=r'call:([A-Za-z_][A-Za-z0-9_.-]*)(\{.*)' if self.compat_repairs else r'call:([A-Za-z_][A-Za-z0-9_.-]*)(\{.*\})'
        match=re.fullmatch(pattern,payload,re.S)
        if not match or match[1] not in self.tools:raise RawProtocolError('Invalid or unknown tool')
        if self.compat_repairs:
            from .raw_gemma_repairs import compatible_arguments
            args,repaired=compatible_arguments(match[2],self.tools[match[1]])
        else:args=Arguments(match[2]).parse();validate(args,self.tools[match[1]]);repaired=False
        event={'type':'tool_call','id':f'{self.prefix}-{self.index}','index':self.index,'name':match[1],'arguments':args,'repair_applied':repaired}
        self.index+=1;return event
    def cancel(self):self.buf='';self.closed=True
    def feed(self,chunk):
        if self.closed:raise RawProtocolError('Stream already terminal')
        if isinstance(chunk,bytes):
            self.bytes_used=True
            try:chunk=self.decoder.decode(chunk,final=False)
            except UnicodeError as exc:self.cancel();raise RawProtocolError('Invalid UTF8') from exc
        elif self.bytes_used:raise RawProtocolError('Cannot mix byte and text chunks')
        if not isinstance(chunk,str):raise RawProtocolError('Invalid chunk type')
        self.buf+=chunk
        try:return self._drain(False)
        except Exception:self.cancel();raise
    def finish(self,stop='stop'):
        if self.closed:raise RawProtocolError('Stream already terminal')
        if stop!='stop':self.cancel();raise RawProtocolError('Incomplete or failed generation')
        try:
            if self.bytes_used:self.buf+=self.decoder.decode(b'',final=True)
            if self.state=='tool' and self.compat_repairs:
                event=self._call(self.buf.removesuffix(self.END));self.buf='';self.state='noise'
                return [event]
            # Pinned upstream flushes a complete tool body at successful EOF.
            # Never repair a string, argument object, name or failed terminal.
            if self.state=='tool':
                candidate=re.fullmatch(r'call:([A-Za-z_][A-Za-z0-9_.-]*)(\{.*\})',self.buf,re.S)
                if candidate and candidate[1] in self.tools:
                    args=Arguments(candidate[2]).parse();validate(args,self.tools[candidate[1]])
                    self.buf+=self.END
            events=self._drain(True)
            if self.state in ('tool','thought') or self.buf:raise RawProtocolError('Incomplete marker, thought or tool')
            return events
        except UnicodeError as exc:raise RawProtocolError('Incomplete UTF8') from exc
        finally:self.closed=True;self.buf=''
    def _drain(self,done):
        events=[]
        while self.buf:
            if self.json_started:
                events.append({'type':'content','text':self.buf});self.buf='';break
            if self.trim_left:
                self.buf=self.buf.lstrip()
                if not self.buf:break
                self.trim_left=False
            if self.state=='noise':
                self.buf=self.buf.lstrip()
                noise_tags=(self.END,'<|tool_response>')
                tag=next((x for x in noise_tags if self.buf.startswith(x)),None)
                if tag:self.buf=self.buf[len(tag):];continue
                if not self.buf:break
                if any(x.startswith(self.buf) for x in noise_tags):
                    if done:self.buf='';self.state='content'
                    break
                self.state='content';continue
            if self.state=='tool':
                end=self._tool_end()
                if end is None:break
                payload=self.buf[:end];self.buf=self.buf[end+len(self.END):]
                events.append(self._call(payload));self.state='noise';continue
            if self.strip_name:
                name='thought\n'
                if name.startswith(self.buf) and len(self.buf)<len(name) and not done:break
                if self.buf.startswith(name):self.buf=self.buf[len(name):]
                self.strip_name=False;continue
            tags=[self.CLOSE] if self.state=='thought' else [self.OPEN,self.CLOSE,self.TOOL,self.END,'<|tool_response>','<turn|>','<|im_end|>']
            found=[(self.buf.find(tag),tag) for tag in tags if tag in self.buf]
            if found:
                pos,tag=min(found);text=self.buf[:pos].rstrip();self.buf=self.buf[pos+len(tag):]
                if text and (self.state!='thought' or self.thinking):events.append({'type':'thinking' if self.state=='thought' else 'content','text':text})
                if tag==self.OPEN:
                    if self.state=='thought':raise RawProtocolError('Nested channel')
                    self.state='thought';self.strip_name=True
                elif tag==self.CLOSE:self.state='content';self.trim_left=True;self.json_started=self.final_json
                elif tag==self.TOOL:self.state='tool'
                else:raise RawProtocolError('Unsupported output boundary')
                continue
            hold=max([len(self.buf[:0])]+[n for tag in tags for n in range(1,len(tag)) if self.buf.endswith(tag[:n])])
            if done and hold:raise RawProtocolError('Incomplete special marker')
            size=len(self.buf)-hold
            if not done:size=len(self.buf[:size].rstrip())
            if size:
                text=self.buf[:size];self.buf=self.buf[size:]
                if self.state!='thought' or self.thinking:events.append({'type':'thinking' if self.state=='thought' else 'content','text':text})
            break
        return events
    def _tool_end(self):
        i=0;quote=None;escape=False
        while i<len(self.buf):
            if quote==Q:
                if self.buf.startswith(Q,i):quote=None;i+=len(Q)
                else:i+=1
            elif quote in ('"',"'"):
                ch=self.buf[i];i+=1
                if escape:escape=False
                elif ch=='\\':escape=True
                elif ch==quote:quote=None
            elif self.buf.startswith(self.END,i):return i
            elif self.buf.startswith(Q,i):quote=Q;i+=len(Q)
            elif self.buf[i] in ('"',"'"):quote=self.buf[i];i+=1
            else:i+=1
        return None
