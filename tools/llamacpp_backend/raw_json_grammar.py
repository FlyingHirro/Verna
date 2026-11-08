"""Engine-pinned schema compilation; final JSON stays strict and unrepaired."""
import copy,functools,hashlib,json,math,subprocess
from pathlib import Path
from jsonschema import Draft202012Validator
from referencing import Registry
from .raw_gemma_parser import RawProtocolError

COMPILER=Path(__file__).resolve().parent/'schema_compiler/schema-compiler.exe'
COMPILER_SHA='00f37d72d5f76cc225938edc26f500aa04170f16546b3a8d3cd78725ffc8d21a'

def schema_for_format(fmt):
    if fmt=='json' or fmt=={}:return {'type':'object'}
    if not isinstance(fmt,dict):raise RawProtocolError('Unsupported JSON format')
    return copy.deepcopy(fmt)

@functools.lru_cache(maxsize=32)
def _compile(schema_text,thinking):
    request=json.dumps({'schema':json.loads(schema_text),'thinking':thinking},ensure_ascii=False,allow_nan=False)
    result=subprocess.run([str(COMPILER)],input=request,capture_output=True,text=True,encoding='utf-8',timeout=30)
    if result.returncode:raise RawProtocolError('Pinned schema compiler rejected schema: '+result.stderr[:1200])
    try:output=json.loads(result.stdout)
    except ValueError as exc:raise RawProtocolError('Invalid schema compiler response') from exc
    if output.get('thinking') is not thinking or not isinstance(output.get('grammar'),str) or not output['grammar']:raise RawProtocolError('Invalid schema compiler result')
    return output['grammar']

def grammar_options(schema,thinking):
    if type(thinking) is not bool:raise RawProtocolError('Thinking requires boolean')
    with COMPILER.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
    if digest!=COMPILER_SHA:raise RawProtocolError('Pinned schema compiler hash mismatch')
    Draft202012Validator.check_schema(schema)
    text=json.dumps(schema,ensure_ascii=False,allow_nan=False,separators=(',',':'))
    body={'grammar':_compile(text,thinking),'grammar_lazy':thinking}
    if thinking:
        body.update(preserved_tokens=['<|channel>','<channel|>'],
                    grammar_triggers=[{'type':1,'value':'<channel|>'}],
                    reasoning_budget_start_tag='<|channel>thought\n',
                    reasoning_budget_end_tags=['<channel|>'],reasoning_budget_tokens=-1)
    return body

def validate_final_json(text,schema):
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:raise RawProtocolError('Duplicate final JSON key')
            result[key]=value
        return result
    def nonfinite(value):raise RawProtocolError('Nonfinite final JSON value')
    def finite_float(value):
        result=float(value)
        if not math.isfinite(result):raise RawProtocolError('Nonfinite final JSON number')
        return result
    try:
        value=json.loads(text,object_pairs_hook=unique,parse_constant=nonfinite,parse_float=finite_float)
        Draft202012Validator(schema,registry=Registry()).validate(value)
    except Exception as exc:
        if isinstance(exc,RawProtocolError):raise
        raise RawProtocolError('Final JSON does not satisfy the original schema') from exc
    return value
