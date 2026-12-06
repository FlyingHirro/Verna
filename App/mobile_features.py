"""Explicit, versioned companion operations over the desktop's stores and executor."""
import hashlib
import json
import re
import tempfile
import time
import uuid
from pathlib import Path

from tools import action_log, conversation_store as chats, workspace_store as store


FILE_LIMIT = 25 * 1024 * 1024
TRANSFER_LIMIT = 100 * 1024 * 1024
TERMINAL = {'completed', 'incomplete', 'interrupted', 'error', 'cancelled'}


class MobileFeatures:
    capabilities = {'workspace': 2, 'chat': 2, 'files': 2, 'alerts': 2}

    def __init__(self, server):
        self.server = server

    @property
    def api(self):
        return self.server.api

    def uploaded(self, cid, file_id):
        if not isinstance(file_id, str) or not re.fullmatch(r'[a-f0-9]{32}', file_id):
            raise ValueError('Identificador de arquivo inválido.')
        folder = self.server.path.parent / 'mobile-uploads' / str(cid) / file_id
        files = [p for p in folder.iterdir() if p.is_file() and not p.name.startswith('.upload-')] if folder.is_dir() else []
        if len(files) != 1 or files[0].resolve() != files[0].absolute():
            raise ValueError('Anexo indisponível nesta conversa.')
        return files[0]

    def upload(self, query, stream, length):
        cid = self.server.cid(query['cid'][0])
        file_id = query['id'][0]
        if not re.fullmatch(r'[a-f0-9]{32}', file_id):
            raise ValueError('Identificador de arquivo inválido.')
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', query['name'][0])[:180].strip(' .') or 'anexo'
        if name.startswith('.upload-') or re.fullmatch(r'(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])', name.split('.')[0]):
            name = '_' + name
        folder = self.server.path.parent / 'mobile-uploads' / str(cid) / file_id
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=folder, prefix='.upload-', delete=False) as target:
            temporary = Path(target.name)
            try:
                remaining = length
                while remaining:
                    chunk = stream.read(min(remaining, 65536))
                    if not chunk:
                        raise ValueError('Transferência interrompida.')
                    target.write(chunk)
                    remaining -= len(chunk)
                target.close()
                with self.server.condition:
                    existing = folder / name
                    if any(p != existing and not p.name.startswith('.upload-') for p in folder.iterdir()):
                        raise ValueError('Identificador já associado a outro arquivo.')
                    if existing.exists():
                        with existing.open('rb') as old, temporary.open('rb') as new:
                            if any(chunk != new.read(len(chunk)) for chunk in iter(lambda: old.read(65536), b'')) or new.read(1):
                                raise ValueError('Identificador já associado a outro arquivo.')
                    else:
                        temporary.replace(existing)
            finally:
                target.close()
                temporary.unlink(missing_ok=True)
        from App.contextual_files import describe
        if query.get('voice') == ['1']:
            return {'id': file_id}
        meta = describe(self.api, existing, cid, register=False)
        return {**self.file_meta(meta), 'id': file_id}

    @staticmethod
    def file_meta(meta):
        return {k: meta.get(k) for k in ('name', 'size', 'kind', 'supported', 'reason', 'thumbnail', 'text_preview', 'artifact_id')}

    @staticmethod
    def check(value):
        if isinstance(value, dict) and value.get('ok') is False:
            raise ValueError(value.get('error') or 'Operação indisponível.')
        return value.get('data', value) if isinstance(value, dict) else value

    def artifact(self, cid, artifact_id):
        item = store.get('artifact', artifact_id)
        if not item or item['conversation_id'] != cid:
            raise ValueError('Resultado indisponível nesta conversa.')
        path = Path(item['path'])
        if not path.is_file() or path.resolve() != path:
            raise ValueError('Arquivo indisponível.')
        return item, path

    def download(self, query):
        cid = self.server.cid(query['cid'][0])
        _, path = self.artifact(cid, query['id'][0])
        if path.stat().st_size > TRANSFER_LIMIT:
            raise ValueError('Arquivo excede 100 MiB.')
        return path

    def history(self, cid, data):
        page = chats.pagina_mensagens(cid, data.get('offset'), limite=40)
        for item in page['items']:
            attachments = sorted(item.get('attachments', []), key=lambda a: a['path'])
            item['attachments'] = [{'name': a['name'], 'index': i} for i, a in enumerate(attachments)]
        return page

    def attachment(self, cid, data):
        mid = int(data['message_id'])
        index = int(data['index'])
        with chats._conectar() as connection:
            paths = connection.execute(
                'SELECT a.path, a.name FROM message_attachments a JOIN mensagens m ON m.id=a.message_id '
                'WHERE m.id=? AND m.conversation_id=? ORDER BY a.path', (mid, cid),
            ).fetchall()
        if not 0 <= index < len(paths):
            raise ValueError('Anexo indisponível nesta conversa.')
        from App.contextual_files import describe
        return self.file_meta(describe(self.api, paths[index][0], cid, paths[index][1]))

    def catalog(self):
        tools = self.api.listar_ferramentas()
        skills = self.api.listar_skills()['skills']
        return {
            'thinking': self.api.obter_opcoes_nivel_thinking(),
            'items': ([{**item, 'kind': 'tool'} for item in tools]
                      + [{'name': s['name'], 'description': s['description'], 'kind': 'skill'} for s in skills]),
        }

    def computer(self):
        runtime = self.api.obter_configuracao_modelo()
        inference = self.api.status_inferencia()
        requests = [{k: row[k] for k in ('duration_ms', 'tokens_per_second', 'prompt_eval_count', 'eval_count', 'status') if k in row}
                    for row in inference.get('requests', [])[:10]]
        return {**self.check(self.api.listar_modelos()), 'services': {
                    name: {'state': data.get('state')} for name, data in self.api.status_servicos().items()},
                'loaded': runtime.get('loaded', False), 'model': runtime.get('model'),
                'memory': inference.get('memory', {}), 'requests': requests}

    ALERT_HOLD = 18
    ALERT_RECHECK = 5

    def alerts(self, wait=None):
        """Current alerts and their digest. With `wait` set to the digest the phone
        already has, hold the request until the alerts change, for up to ALERT_HOLD
        seconds, so a background phone wakes its radio rarely instead of polling.
        Approvals and task events wake the hold at once; reminders are rechecked
        every ALERT_RECHECK seconds here on the PC."""
        deadline, token, server = time.monotonic() + self.ALERT_HOLD, self.server.token, self.server.server
        while True:
            data = self.alert_rows()
            digest = hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()[:32]
            remaining = deadline - time.monotonic()
            if (wait != digest or remaining <= 0 or self.server.server is not server
                    or server is None or self.server.token != token):
                return {**data, 'digest': digest}
            with self.server.condition:
                self.server.condition.wait(timeout=min(self.ALERT_RECHECK, remaining))

    def alert_rows(self):
        from App.activity_inbox import events
        from tools.reminders import list_reminders
        with self.server.condition:
            approvals = [{'kind': kind, 'id': str(item['id']), 'conversation_id': item.get('conversation_id'),
                          'task_id': item.get('task_id'), 'instance': self.server.instance}
                         for kind, item in self.server.pending.items()]
        reminders = [{'id': row['id'], 'at': row['notified_at']} for row in list_reminders(True) if row.get('notified_at')]
        reminders.sort(key=lambda row: row['at'], reverse=True)
        return {'approvals': approvals, 'tasks': events()['items'][:40], 'reminders': reminders[:40]}

    def route(self, method, path, query, data):
        if method == 'GET':
            if path == '/v2/catalog':
                return 200, self.catalog()
            if path == '/v2/computer':
                return 200, self.computer()
            if path == '/v2/alerts':
                wait = query.get('wait', [''])[0]
                if wait and not re.fullmatch(r'[a-f0-9]{32}', wait):
                    raise ValueError('Resumo de alertas inválido.')
                return 200, self.alerts(wait or None)
        if method != 'POST':
            return 404, {'error': 'Operação não encontrada.'}
        if path == '/v2/messages':
            return self.server.send(data, rich=True)
        if path == '/v2/request':
            key = data['request_id']
            if not isinstance(key, str) or not 8 <= len(key) <= 80:
                raise ValueError('Identificador do pedido inválido.')
            record = self.server.lookup(key)
            return 200, {'record': {k: record[k] for k in ('conversation_id', 'request_id', 'status')} if record else None}
        if path == '/v2/conversations':
            return 200, self.conversations(data)
        if path == '/v2/tasks':
            return 200, self.tasks(data)
        if path == '/v2/workspace':
            return 200, self.workspace(data)
        if path == '/v2/model-unload':
            return 200, self.check(self.api.descarregar_modelo())
        if path in {'/v2/history', '/v2/files', '/v2/voice'}:
            cid = self.server.cid(data['conversation_id'])
            if path == '/v2/history':
                return 200, self.history(cid, data)
            if path == '/v2/files':
                return 200, self.files(cid, data)
            audio = self.uploaded(cid, data['id'])
            if audio.suffix.lower() != '.wav':
                raise ValueError('Áudio WAV esperado.')
            try:
                return 200, self.api._voice.transcribe_file(audio)
            finally:
                audio.unlink(missing_ok=True)
        return 404, {'error': 'Operação não encontrada.'}

    def conversations(self, data):
        action = data['action']
        if action == 'list':
            project_id = str(data.get('project_id', 'all'))
            query = str(data.get('query', '')).casefold()[:200]
            items = [c for c in self.api.listar_conversas()
                     if (project_id == 'all' or (c['project_id'] or '') == project_id)
                     and query in c['titulo'].casefold()]
            offset = max(0, int(data.get('offset', 0)))
            return {'items': items[offset:offset + 60], 'next_offset': offset + 60 if len(items) > offset + 60 else None}
        if action == 'search':
            return self.check(self.api.workspace('conversation_search', data))
        cid = self.server.cid(data['conversation_id'])
        if action == 'get':
            return {'id': cid, 'project_id': store.project_for(cid)}
        if action == 'rename':
            title = str(data['title']).strip()[:120]
            if not title:
                raise ValueError('Informe um título.')
            self.api.renomear_conversa(cid, title)
        elif action == 'delete':
            self.api.excluir_conversa(cid)
        elif action == 'branch':
            point = chats.localizar_mensagem(data['message_id'])
            if not point or point['conversation_id'] != cid:
                raise ValueError('Mensagem indisponível nesta conversa.')
            return self.check(self.api.workspace('conversation_branch', data))
        else:
            raise ValueError('Ação de conversa inválida.')
        return {'ok': True}

    def tasks(self, data):
        action = data['action']
        if action == 'list':
            offset = max(0, int(data.get('offset', 0)))
            tasks = store.listing('task', limit=41, offset=offset)
            return {'items': [{k: t.get(k) for k in ('id', 'conversation_id', 'objective', 'status')} for t in tasks[:40]],
                    'next_offset': offset + 40 if len(tasks) > 40 else None}
        task = store.get('task', data['id'])
        if not task or (data.get('conversation_id') is not None and task['conversation_id'] != self.server.cid(data['conversation_id'])):
            raise ValueError('Tarefa indisponível nesta conversa.')
        if action == 'detail':
            from App.contextual_activity import snapshot
            cid = task['conversation_id']
            return {**{k: task.get(k) for k in ('id', 'conversation_id', 'objective', 'status', 'result', 'agents')},
                    'events': [{**row, 'result': action_log._text(row.get('result'))[:6000],
                                'arguments': action_log._text(row.get('arguments'))[:6000]} for row in task.get('events', [])[-40:]],
                    'context': snapshot(cid, before=data.get('before'), task_id=task['id']),
                    'files': [{'id': a['id'], 'name': a['name']} for a in store.listing('artifact') if a.get('task_id') == task['id']]}
        if action not in {'cancel', 'resume'}:
            raise ValueError('Ação de tarefa inválida.')
        return self.check(self.api.workspace('task_' + action, {'id': task['id'], 'conversation_id': task['conversation_id']}))

    def files(self, cid, data):
        action = data['action']
        if action == 'attachment':
            return self.attachment(cid, data)
        if action == 'staged-preview':
            from App.contextual_files import describe
            return self.file_meta(describe(self.api, self.uploaded(cid, data['id']), cid, register=False))
        if action == 'list':
            return {'items': [{'id': a['id'], 'name': a['name']} for a in store.listing('artifact') if a['conversation_id'] == cid]}
        if action == 'screen':
            result = self.check(self.api.workspace('screen', {'conversation_id': cid, 'compact': True}))
            source = Path(result['path'])
            file_id = uuid.uuid4().hex
            try:
                with source.open('rb') as f:
                    return self.upload({'cid': [str(cid)], 'id': [file_id], 'name': ['Captura do PC.png']}, f, source.stat().st_size)
            finally:
                source.unlink(missing_ok=True)
        if action == 'preview':
            item, path = self.artifact(cid, data['id'])
            if path.suffix.lower() in {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp'}:
                from App.contextual_files import describe
                meta = describe(self.api, path, cid, item['name'])
                if not meta['thumbnail']:
                    raise ValueError(meta['reason'] or 'Prévia indisponível.')
                return {'type': 'image', 'url': meta['thumbnail']}
            return self.check(self.api.workspace('artifact_preview', {'conversation_id': cid, 'id': item['id'], 'page': data.get('page', 0)}))
        raise ValueError('Ação de arquivos inválida.')

    def workspace(self, data):
        action = data['action']
        if action == 'projects':
            keys = ('id', 'name', 'instructions', 'archived')
            return {'items': [{k: item.get(k) for k in keys} for item in store.listing('project')]}
        if action == 'project_save':
            old = store.get('project', data.get('id')) or {}
            args = {k: data[k] for k in ('id', 'name', 'instructions', 'archived') if k in data}
            args.update(folder=old.get('folder', ''), files=old.get('files', []))
            item = self.check(self.api.workspace(action, args))
            return {k: item.get(k) for k in ('id', 'name', 'instructions', 'archived')}
        if action == 'project_assign':
            cid = self.server.cid(data['conversation_id'])
            project_id = data.get('project_id')
            return self.check(self.api.workspace(action, {'conversation_id': cid, 'project_id': project_id}))
        if action == 'reminders':
            return self.api.listar_lembretes()
        if action == 'reminder':
            return self.check(self.api.alterar_lembrete({k: data[k] for k in ('acao', 'id', 'texto', 'quando', 'em_segundos', 'repetir_minutos') if k in data}))
        allowed = {
            'memory_list': ('offset', 'query'), 'memory_save': ('key', 'value'), 'memory_delete': ('key',),
            'routine': ('action', 'id', 'name', 'prompt', 'project_id', 'schedule', 'when', 'minutes', 'weekdays', 'clock', 'timezone', 'enabled'),
            'routine_run': ('id',), 'inbox_list': ('include_dismissed',),
            'inbox_update': ('task_id', 'revision', 'action'), 'inbox_config': ('days', 'limit'),
        }
        if action in allowed:
            args = {k: v for k, v in data.get('values', {}).items() if k in allowed[action]}
            return self.check(self.api.workspace(action, args))
        raise ValueError('Ação de workspace inválida.')
