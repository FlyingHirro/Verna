"""Inbox derives lightweight references from persisted task records, never tool output."""
import time
from tools import workspace_store as store, action_log, conversation_store as chats

STATUSES={'completed','incomplete','interrupted','error','cancelled'}


def revision(task):
    return f"{task['status']}:{task.get('finished') or task.get('started') or task.get('updated')}"


def config(args=None):
    old=store.get('setting','ui-inbox-config') or {'days':30,'limit':100}
    if args is not None:
        old=store.save('setting',{'days':max(1,min(365,int(args.get('days',old['days'])))),
                                  'limit':max(10,min(500,int(args.get('limit',old['limit']))))},'ui-inbox-config')
    return {'days':old['days'],'limit':old['limit']}


def events(include_dismissed=False):
    options=config();cutoff=time.time()-options['days']*86400
    states={s['id']:s for s in store.listing('setting') if s['id'].startswith('ui-inbox:')}
    for old in list(states.values())[500:]: store.delete('setting',old['id'])
    candidates=[task for task in store.listing('task') if task.get('status') in STATUSES and
                (task.get('finished') or task.get('started') or task['updated'])>=cutoff]
    candidates.sort(key=lambda task:task.get('finished') or task.get('started') or task['updated'],reverse=True)
    with chats._conectar() as conn:
        available={row[0] for row in conn.execute('SELECT id FROM conversations')}
    rows=[]
    for task in candidates[:options['limit']]:
        rev=revision(task);ack=states.get('ui-inbox:'+task['id'],{})
        if ack.get('revision')!=rev: ack={}
        row={'task_id':task['id'],'conversation_id':task.get('conversation_id'),'status':task['status'],'revision':rev,
             'title':action_log._text(task.get('objective') or 'Operação')[:180],
             'seen':bool(ack.get('seen')),'dismissed':bool(ack.get('dismissed')),
             'at':task.get('finished') or task.get('started') or task['updated'],
             'conversation_available':task.get('conversation_id') in available}
        rows.append(row)
    rows.sort(key=lambda r:r['at'],reverse=True);rows=rows[:options['limit']]
    unread=sum(not r['seen'] and not r['dismissed'] for r in rows)
    return {'items':[r for r in rows if include_dismissed or not r['dismissed']], 'unread':unread,'config':options}


def update(args):
    task=store.get('task',args['task_id'])
    if not task or task.get('status') not in STATUSES: raise ValueError('Operação não disponível na caixa de entrada')
    rev=revision(task)
    if args.get('revision')!=rev: raise ValueError('O evento mudou. Atualize a caixa de entrada.')
    key='ui-inbox:'+task['id'];old=store.get('setting',key) or {}
    if old.get('revision')!=rev: old={}
    action=args.get('action')
    if action not in {'seen','dismiss','restore'}: raise ValueError('Ação da caixa de entrada inválida')
    return store.save('setting',{'task_id':task['id'],'revision':rev,'seen':True,
            'dismissed':action=='dismiss' or action=='seen' and bool(old.get('dismissed'))},key)
