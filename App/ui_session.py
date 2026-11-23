"""Small recovery snapshots; never replay work or persist attachments/credentials."""
import json
import re
import time
from tools import workspace_store as store, conversation_store as chats, action_log

MAX_DRAFT = 76880
SENSITIVE = re.compile(r'(?i)(?:-----BEGIN [\w ]*PRIVATE KEY-----|\b[\w-]*(?:token|password|secret|senha|segredo|api_key)[\w-]*\s*[=:]\s*\S+)')


def load(cid):
    saved = store.get('setting', f'ui-draft:{cid}')
    if not saved or time.time() - saved.get('updated', 0) > 30 * 86400:
        return None
    return {k: saved.get(k) for k in ('draft', 'position', 'draft_blocked')}


def activate(cid):
    store.save('setting', {'conversation_id':cid}, 'ui-session')


def save(cid, args, activate_current=True):
    if not chats.conversa_existe(cid):
        raise ValueError('Conversa não encontrada')
    draft = str(args.get('draft', ''))
    secret = bool(SENSITIVE.search(draft)) or action_log.redact(draft) != draft
    try:
        parsed = json.loads(draft)
        secret = secret or action_log.redact(parsed) != parsed
    except (ValueError, TypeError):
        pass
    blocked = secret or len(draft) > MAX_DRAFT
    position = args.get('position') or {}
    clean = {'top': max(0, min(float(position.get('top', 0)), 1e9)),
             'shown': max(120, min(int(position.get('shown', 120)), 100000)),
             'follow': bool(position.get('follow', True)),
             'anchor_id': int(position['anchor_id']) if position.get('anchor_id') else None,
             'anchor_offset': max(-10000, min(float(position.get('anchor_offset', 0)), 10000))}
    store.save('setting', {'draft': '' if blocked else draft, 'draft_blocked': blocked, 'position': clean}, f'ui-draft:{cid}')
    if activate_current: activate(cid)
    drafts = [s for s in store.listing('setting') if s['id'].startswith('ui-draft:')]
    for old in drafts[30:]:
        store.delete('setting', old['id'])
    return {'saved': True, 'draft_blocked': blocked}


def recover():
    interrupted = []
    for task in store.listing('task'):
        if task.get('status') in {'running', 'queued', 'waiting', 'resuming'} and not store.owned_by_live_process(task):
            interrupted.append({'task_id': task['id'], 'conversation_id': task.get('conversation_id'),
                                'recoverable': bool(task.get('objective') and chats.conversa_existe(task.get('conversation_id', 0)))})
    store.interrupt_stale(skip_live_owners=True)
    # A terminal-owned engine is running actions right now: they are not interrupted.
    from App import local_host
    actions = [] if local_host.live_cli_host(local_host.REGISTRATION) else action_log.recover_interrupted()
    return {'operations': interrupted[:100], 'unconfirmed_actions': actions}
