"""Recover audited actions for the owning conversation without executing them."""
import re
from tools import action_log, execution_control
from tools.toolkit_support import schema, prop, result

SCHEMA = schema('action_history', 'Read actual tool arguments/results from this conversation after context pruning or interruption. Never replays an operation. Use before for pagination or action_id for one entry; query/tool filter the list instead of paging through it.', {
    'action_id': prop('integer'), 'before': prop('integer'),
    'offset': prop('integer', minimum=0, description='Text offset for one action_id; use next_offset to read long results.'),
    'limit': prop('integer', minimum=1, maximum=20),
    'tool': prop(description='Exact tool name filter for the list'),
    'query': prop(description='Case-insensitive text filter on tool name, arguments and result (list only)')}, [])

def run(args):
    control=execution_control.current()
    conversation=(getattr(control,'info',{}) or {}).get('conversation_id')
    if conversation is None:raise ValueError('No owning conversation for action history')
    identity=args.get('action_id')
    offset=max(0,int(args.get('offset',0)))
    if offset and identity is None:raise ValueError('Text offset requires action_id')
    with action_log._connect() as conn:
        if identity is not None:
            rows=conn.execute('SELECT * FROM actions WHERE conversation_id=? AND id=?',(conversation,identity)).fetchall()
        else:
            where='conversation_id=? AND id<?'
            params=[conversation,args.get('before',2**63-1)]
            tool=args.get('tool')
            if isinstance(tool,str) and tool.strip():
                where+=' AND tool=?'
                params.append(tool.strip())
            query=args.get('query')
            if isinstance(query,str) and query.strip():
                escaped=re.sub(r'[%_\\]', lambda m: '\\'+m.group(0), query.strip().casefold())
                where += " AND (lower(tool) LIKE ? ESCAPE '\\' OR lower(arguments) LIKE ? ESCAPE '\\' OR lower(result) LIKE ? ESCAPE '\\')"
                params.extend([('%'+escaped+'%')]*3)
            rows=conn.execute(f'SELECT * FROM actions WHERE {where} ORDER BY id DESC LIMIT ?',
                (*params,max(1,min(20,args.get('limit',5))))).fetchall()
    entries=[]
    for row in rows:
        entry=dict(row)
        for field in ('arguments','result'):
            value=entry.get(field) or ''
            entry[field]=value[offset:offset+12000]
            if len(value)>offset+12000:entry[field+'_truncated']=True
        if identity is not None and any(entry.get(f+'_truncated') for f in ('arguments','result')):
            entry['next_offset']=offset+12000
        entries.append(entry)
    return result({'actions':entries,'next_before':entries[-1]['id'] if entries and identity is None else None})
