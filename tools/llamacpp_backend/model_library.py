"""Bounded GGUF discovery; weights stay on disk and templates are never executed here."""
import ast,hashlib,json,os,re,struct
from pathlib import Path
from .settings import chat_profile

_TYPES={0:'B',1:'b',2:'H',3:'h',4:'I',5:'i',6:'f',7:'?',10:'Q',11:'q',12:'d'}
def read_metadata(path):
    with Path(path).open('rb') as f:
        size=Path(path).stat().st_size
        def take(n):
            if n<0 or f.tell()+n>min(size,128*1024*1024):raise ValueError('Invalid or oversized GGUF metadata')
            value=f.read(n)
            if len(value)!=n:raise ValueError('Truncated GGUF')
            return value
        def number(fmt):return struct.unpack('<'+fmt,take(struct.calcsize('<'+fmt)))[0]
        def string(keep=True):
            n=number('Q')
            if keep:return take(n).decode('utf-8')
            if f.tell()+n>min(size,128*1024*1024):raise ValueError('Oversized GGUF metadata')
            f.seek(n,1)
        def value(kind,keep=True,depth=0):
            if depth>2:raise ValueError('Nested GGUF arrays')
            if kind in _TYPES:return number(_TYPES[kind])
            if kind==8:return string(keep)
            if kind==9:
                item,count=number('I'),number('Q')
                if count>2000000:raise ValueError('Oversized GGUF array')
                for _ in range(count):value(item,False,depth+1)
                return None
            raise ValueError('Unknown GGUF metadata type')
        if take(4)!=b'GGUF' or number('I') not in (2,3):raise ValueError('Expected GGUF v2/v3')
        number('Q');count=number('Q')
        if count>100000:raise ValueError('Too many GGUF metadata entries')
        data={}
        for _ in range(count):
            key=string();kind=number('I')
            keep=(key.startswith('general.') or key.endswith(('.block_count','.context_length','.pooling_type','.nextn_predict_layers')) or key=='tokenizer.chat_template' or key.startswith('quantize.imatrix.') or key in ('imatrix.chunk_count','imatrix.chunk_size'))
            result=value(kind,keep)
            if keep:data[key]=result
    return data

def imatrix(data):
    """Describe the importance matrix llama-quantize recorded, or None when it used none."""
    def text(key):
        value=data.get('quantize.imatrix.'+key)
        if not isinstance(value,str) or not value.strip():return None
        # Quantizers record their own local path; only the file name means anything here.
        return value.replace('\\','/').rstrip('/').rsplit('/',1)[-1] or None
    def count(key):return _count(data.get('quantize.imatrix.'+key))
    info={'file':text('file'),'dataset':text('dataset'),'entries':count('entries_count'),'chunks':count('chunks_count')}
    return info if any(v is not None for v in info.values()) else None

def _count(value):
    return value if isinstance(value,int) and not isinstance(value,bool) and value>=0 else None

def _companion(info,path,files):
    """Find the imatrix GGUF shipped beside a model that records using it."""
    for candidate,chunks in files:
        if candidate.parent!=path.parent:continue
        named=info['file'] is not None and candidate.name==info['file']
        counted=info['chunks'] is not None and chunks==info['chunks']
        # A recorded chunk count that disagrees means another run's matrix, whatever its name.
        if (named or counted) and not (info['chunks'] is not None and chunks is not None and chunks!=info['chunks']):
            return candidate.name
    return None

def thinking_from_template(template):
    """Thinking values a chat template accepts, read from its declared contract."""
    toggle='enable_thinking' in template
    thinking=[False,True] if toggle else ([True] if '<think>' in template or 'thinking' in template.lower() else [False])
    if 'reasoning_effort' in template:
        # Read the template's declared contract; Qwen variants differ (high vs xhigh).
        match=re.search(r'\b(?:resolved_)?reasoning_effort\s+(?:not\s+)?in\s*(\([^()]+\)|\[[^\[\]]+\])',template)
        levels=[]
        if match:
            try:
                declared=ast.literal_eval(match.group(1))
                declared=set(declared)
                # Aliases the template remaps onto a declared level (Gyro-S: 'high' -> 'xhigh').
                for alias,target in re.findall(r"reasoning_effort\s*==\s*['\"](\w+)['\"]\s*-?%\}\s*\{%-?\s*set\s+(?:resolved_)?reasoning_effort\s*=\s*['\"](\w+)['\"]",template):
                    if target in declared:declared.add(alias)
                levels=[level for level in ('low','medium','high','xhigh','max') if level in declared]
            except (ValueError,SyntaxError,TypeError):pass
        if levels:thinking=([False] if toggle else [])+levels
    default='medium' if 'medium' in thinking else (True if True in thinking else thinking[-1])
    return {'thinking_values':thinking,'thinking_default':default,'thinking_toggle':toggle}

def metadata(path):
    data=read_metadata(path)
    if data.get('general.type')=='imatrix':
        # llama-imatrix output: input to llama-quantize, never loaded by llama-server.
        return {'kind':'imatrix','chunks':_count(data.get('imatrix.chunk_count')),'name':Path(path).name}
    architecture=data.get('general.architecture','unknown');template=data.get('tokenizer.chat_template') or ''
    think=thinking_from_template(template);thinking,default,toggle=think['thinking_values'],think['thinking_default'],think['thinking_toggle']
    quantization={0:'F32',1:'F16',2:'Q4_0',3:'Q4_1',7:'Q8_0',8:'Q5_0',9:'Q5_1',10:'Q2_K',11:'Q3_K_S',12:'Q3_K_M',13:'Q3_K_L',14:'Q4_K_S',15:'Q4_K_M',16:'Q5_K_S',17:'Q5_K_M',18:'Q6_K',19:'IQ2_XXS',20:'IQ2_XS',21:'Q2_K_S',22:'IQ3_XS',23:'IQ3_XXS',24:'IQ1_S',25:'IQ4_NL',26:'IQ3_S',27:'IQ3_M',28:'IQ2_S',29:'IQ2_M',30:'IQ4_XS',31:'IQ1_M',32:'BF16',36:'TQ1_0',37:'TQ2_0',38:'MXFP4_MOE',39:'NVFP4',40:'Q1_0',41:'Q2_0',42:'F8_E4M3'}.get(data.get('general.file_type'))
    return {'architecture':architecture,'layers':data.get(architecture+'.block_count'), 'quantization':quantization,
            'context':data.get(architecture+'.context_length',76880),'name':data.get('general.name',Path(path).stem),
            'template':bool(template),'thinking_values':thinking,'thinking_default':default,'thinking_toggle':toggle,'thinking_source':'chat_template',
            'mtp_layers':data.get(architecture+'.nextn_predict_layers',0),'imatrix':imatrix(data),
            'kind':'embedding' if 'embed' in architecture or architecture+'.pooling_type' in data else ('projector' if architecture=='clip' else 'chat')}

def catalog(config):
    model = chat_profile(config).get('model')
    directory = config.get('models_directory') or (Path(model).parent if model else None)
    if directory is None:
        return {'directory': '', 'models': [], 'errors': []}
    root = Path(directory).resolve()
    selected = str(Path(model).resolve()) if model else None
    excluded={str(Path(config[k]).resolve()) for k in ('draft','projector') if config.get(k)}
    if config.get('embedding',{}).get('model'):excluded.add(str(Path(config['embedding']['model']).resolve()))
    items=[];errors=[];imatrices=[]
    paths=set(root.rglob('*.gguf'))
    if selected and Path(selected).is_file():paths.add(Path(selected))
    for index,path in enumerate(sorted(paths)):
        if index>=256:break
        if str(path.resolve()) in excluded or (str(path.resolve())!=selected and not path.resolve().is_relative_to(root)):continue
        try:
            info=metadata(path)
            if info['kind']=='imatrix':imatrices.append((path.resolve(),info['chunks']))
            if info['kind']!='chat' or not info['template']:continue
            items.append({**info,'path':str(path.resolve()),'selected':str(path.resolve())==selected})
        except (OSError,ValueError,UnicodeError) as exc:errors.append({'path':str(path),'error':str(exc)})
    for item in items:
        if item['imatrix']:item['imatrix']={**item['imatrix'],'companion':_companion(item['imatrix'],Path(item['path']),imatrices)}
    return {'directory':str(root),'models':items,'errors':errors}

def profile(config,path,digest=True):
    """Chat profile for a GGUF. digest=False reads only its header (previews), never hashing weights."""
    resolved=Path(path).resolve()
    if digest:
        item=next((m for m in catalog(config)['models'] if m['path']==str(resolved)),None)
    else:
        info=metadata(resolved)
        item={**info,'path':str(resolved)} if info['kind']=='chat' and info['template'] else None
    if item is None:raise ValueError('Escolha um GGUF de chat válido da pasta de modelos.')
    sha=None
    if digest:
        from .settings import file_hash
        sha=file_hash(resolved)
    return {k:v for k,v in {**item,'model':str(resolved),'model_sha256':sha,'alias':resolved.stem}.items() if k not in ('selected','path')}
