"""Offline pinned-template renderer prototype; no server or production installation."""
import base64,copy,hashlib,json,re
from pathlib import Path
from jinja2.sandbox import ImmutableSandboxedEnvironment
from .openai_stream import messages_to_openai
from .raw_gemma_parser import RawProtocolError

TEMPLATE_SHA='5656f8efa70ddac3ac3f7db73e9134002fb005a3b786eda79c6e0e14bb7dec93'
DEFAULT_TEMPLATE=Path(__file__).resolve().parent/'templates/raw-gemma-parity.jinja'

class RawRenderer:
    def __init__(self,path=DEFAULT_TEMPLATE):
        source=Path(path).read_bytes()
        if hashlib.sha256(source).hexdigest()!=TEMPLATE_SHA:raise RawProtocolError('Unverified renderer template')
        self.template=ImmutableSandboxedEnvironment().from_string(source.decode('utf-8'))
    def render(self,messages,tools,*,thinking=False,media_marker=None,input_wire='native'):
        if type(thinking) is not bool:raise RawProtocolError('Thinking requires explicit boolean')
        if not messages:raise RawProtocolError('Empty history')
        normalized=messages_to_openai(copy.deepcopy(messages));images=[]
        if input_wire not in ('native','ollama_openai'):raise RawProtocolError('Unsupported input wire')
        if input_wire=='ollama_openai':
            expanded=[]
            for message in normalized:
                if isinstance(message.get('content'),list):
                    if message['role']!='user':raise RawProtocolError('OpenAI multipart compatibility currently supports user messages only')
                    for part in message['content']:
                        if part.get('type')=='text':expanded.append({**message,'content':part['text']})
                        elif part.get('type')=='image_url':expanded.append({**message,'content':[part]})
                        else:raise RawProtocolError('Unsupported OpenAI multipart part')
                else:expanded.append(message)
            normalized=expanded
        tools=copy.deepcopy(tools)
        def lower_unions(schema):
            if not isinstance(schema,dict):return
            if 'anyOf' in schema and 'type' not in schema:
                branches=schema['anyOf'];types=[]
                if not isinstance(branches,list) or not branches or any(not isinstance(b,dict) or set(b)!={'type'} for b in branches):raise RawProtocolError('Unsupported complex anyOf rendering')
                for branch in branches:
                    for kind in branch['type'] if isinstance(branch['type'],list) else [branch['type']]:
                        if kind not in types:types.append(kind)
                schema['type']=types[0] if len(types)==1 else types;schema.pop('anyOf')
            for child in schema.get('properties',{}).values():lower_unions(child)
            lower_unions(schema.get('items'))
        for tool in tools:lower_unions(tool['function'].get('parameters',{}))
        for message in normalized:
            if message['role'] not in ('system','developer','user','assistant','tool'):raise RawProtocolError('Unsupported role')
            for call in message.get('tool_calls',[]):
                call['function']['arguments']=json.loads(call['function']['arguments'])
            content=message.get('content','')
            if isinstance(content,list):
                parts=[]
                for item in content:
                    if item.get('type')=='text':
                        if not isinstance(item.get('text'),str):raise RawProtocolError('Invalid text part')
                        parts.append({'type':'text','text':item['text']})
                    elif item.get('type')=='image_url':
                        uri=item.get('image_url',{}).get('url','')
                        match=re.fullmatch(r'data:image/[a-zA-Z0-9.+-]+;base64,([A-Za-z0-9+/=]+)',uri)
                        if not match:raise RawProtocolError('Image requires embedded base64; no remote fetch')
                        try:data=base64.b64decode(match[1],validate=True)
                        except ValueError as exc:raise RawProtocolError('Invalid image base64') from exc
                        if not data:raise RawProtocolError('Empty image')
                        images.append(match[1]);parts.append({'type':'image'})
                    else:raise RawProtocolError('Unsupported content part')
                message['content']=parts
            elif not isinstance(content,str):raise RawProtocolError('Invalid message content')
            text_parts=[x['text'] for x in message['content'] if x.get('type')=='text'] if isinstance(message.get('content'),list) else [content]
            if any('<|image|>' in text for text in text_parts):raise RawProtocolError('Literal image marker is ambiguous')
        if images and (not isinstance(media_marker,str) or not re.fullmatch(r'<__media_[A-Za-z0-9_-]+__>',media_marker)):raise RawProtocolError('Verified runtime media marker required')
        text=self.template.render(messages=normalized,tools=copy.deepcopy(tools),bos_token='<bos>',add_generation_prompt=True,enable_thinking=thinking)
        if not text.startswith('<bos>'):raise RawProtocolError('Missing leading BOS')
        if text.count('<|image|>')!=len(images):raise RawProtocolError('Image marker/payload cardinality mismatch')
        if images:
            if media_marker in text:raise RawProtocolError('Input collides with runtime media marker')
            return {'rendered_with_bos':text,'prompt':{'prompt_string':text[5:].replace('<|image|>',media_marker),'multimodal_data':images},'image_count':len(images)}
        return {'rendered_with_bos':text,'prompt':text[5:],'image_count':0}
