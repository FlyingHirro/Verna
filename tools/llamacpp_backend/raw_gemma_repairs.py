"""Isolated pinned-Ollama-compatible candidates; never repairs IDs or structured scalars."""
import re
Q='<|"|>'

def single_quoted_values(s):
    # Preserve existing Gemma/JSON strings; normalize complete single-quoted values.
    out=[];i=0;changed=False
    while i<len(s):
        if s.startswith(Q,i):
            end=s.find(Q,i+len(Q))
            if end<0:out.append(s[i:]);break
            out.append(s[i:end+len(Q)]);i=end+len(Q);continue
        if s[i]=='"':
            end=quoted_end(s,i,'"')
            if end is None:out.append(s[i:]);break
            out.append(s[i:end]);i=end;continue
        if s[i]=="'" and s[:i].rstrip().endswith(':'):
            end=quoted_end(s,i,"'")
            if end is not None:
                out.append(Q+s[i+1:end-1]+Q);i=end
                if s.startswith(Q,i):i+=len(Q)
                changed=True;continue
        out.append(s[i]);i+=1
    return ''.join(out)

def missing_string_delimiter(s):
    if s.count(Q)%2:
        index=len(s.rstrip())
        if index and s[index-1] in '}]':index-=1
        return s[:index]+Q+s[index:]
    return s

def syntax_candidate(s):
    result=missing_string_delimiter(single_quoted_values(s))
    return close_object(result) if result!=s else result

def repair_candidates(text,schema):
    candidates=[syntax_candidate(text)];raw=raw_string_candidate(text,schema)
    if raw is not None:candidates.append(close_object(syntax_candidate(raw)))
    return list(dict.fromkeys(candidates))

def quoted_end(s,start,quote):
    escaped=False
    for i in range(start+1,len(s)):
        if s[i]==quote and not escaped:return i+1
        escaped=s[i]=='\\' and not escaped
        if s[i]!='\\':escaped=False
    return None

def close_object(s):
    if s.lstrip().startswith('{') and not s.rstrip().endswith('}'):
        end=len(s.rstrip());return s[:end]+'}'+s[end:]
    return s

def accepts_string(prop):
    kinds=prop.get('type',[]);kinds=[kinds] if isinstance(kinds,str) else kinds
    return 'string' in kinds or any(accepts_string(b) for b in prop.get('anyOf',[]) if isinstance(b,dict))

def raw_string_candidate(s,schema):
    props=schema.get('properties',{});i=0
    while i<len(s):
        if s.startswith(Q,i):
            end=s.find(Q,i+len(Q))
            if end<0:return None
            i=end+len(Q);continue
        if s[i]=='"':
            end=quoted_end(s,i,'"')
            if end is None:return None
            i=end;continue
        if s[i] in '{,':
            m=re.match(r'\s*([A-Za-z_][A-Za-z0-9_]*)\s*:',s[i+1:])
            if m and m[1] in props and accepts_string(props[m[1]]):
                start=i+1+m.end();check=start
                while check<len(s) and s[check].isspace():check+=1
                structured=check<len(s) and (s.startswith(Q,check) or s[check] in "'\"{[-0123456789tfn")
                if not structured:
                    end=None
                    for next_key in re.finditer(r',\s*([A-Za-z_][A-Za-z0-9_]*)\s*:',s[start:]):
                        if next_key[1] in props:end=start+next_key.start();break
                    if end is None:
                        end=len(s.rstrip())
                        if end>start and s[end-1]=='}':end-=1
                        else:end=len(s)
                    return s[:start]+Q+s[start:end]+Q+s[end:]
        i+=1
    return None

def compatible_arguments(text,schema):
    from .raw_gemma_parser import Arguments,validate,RawProtocolError
    try:
        args=Arguments(text).parse();validate(args,schema);return args,False
    except RawProtocolError as original:
        for candidate in repair_candidates(text,schema):
            if candidate==text:continue
            try:args=Arguments(candidate).parse();validate(args,schema);return args,True
            except RawProtocolError:pass
        raise original
