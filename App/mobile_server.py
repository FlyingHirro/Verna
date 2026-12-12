"""Opt-in companion API. Uses the desktop Api and its existing task/approval path.

No model, public tunnel, arbitrary RPC dispatch or second inference service.
"""
import hmac
import os
import hashlib
import json
import secrets
import socket
import threading
import shutil
import uuid
from collections import OrderedDict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from tools import conversation_store as chats, workspace_store as store
from App.mobile_features import MobileFeatures, FILE_LIMIT
from App import tailscale_connection


class _Tail:
    """The last `limit` characters of a growing text, appended in O(1)."""

    def __init__(self, limit):
        self.limit, self.parts, self.size = limit, [], 0

    def add(self, text):
        if text:
            self.parts.append(text)
            self.size += len(text)
            if self.size > 2 * self.limit:
                self.parts = [self.value()]
                self.size = len(self.parts[0])

    def clear(self):
        self.parts, self.size = [], 0

    def value(self):
        return ''.join(self.parts)[-self.limit:]


class MobileServer:
    def __init__(self, api, config_path=None):
        self.api = api
        # The bearer token lets a phone send messages that run tools: it lives in
        # the private data folder, not in the (cloud-synced) application folder.
        from tools.toolkit_support import DATA_DIR
        self.path = Path(config_path or Path(DATA_DIR) / 'mobile.json')
        self.legacy_path = None if config_path else Path(__file__).resolve().parents[1] / '.runtime' / 'mobile.json'
        self.token = ''
        self.server = None
        self.thread = None
        self.instance = uuid.uuid4().hex
        self.condition = threading.Condition(threading.RLock())
        self.events = deque(maxlen=2048)
        self.sequence = 0
        self.requests = OrderedDict()
        self.pending = {}
        self.live = {}
        self.slots = threading.BoundedSemaphore(24)
        self.features = MobileFeatures(self)

    def publish(self, kind, data):
        with self.condition:
            if kind in ('text', 'thought'):
                # Chunks, joined only when a phone asks: rebuilding a 240 KB string
                # per token ran on the inference thread under this lock.
                cid = str(data.get('conversation_id'))
                live = self.live.setdefault(cid, {'text': _Tail(240000), 'thought': _Tail(120000),
                                                  'kept': _Tail(240000)})
                if kind == 'thought':
                    live['thought'].add(str(data.get('text', '')))
                elif data.get('kind') == 'reset':
                    live['text'].clear()
                elif data.get('kind') == 'keep':
                    # Text shown before tool calls stays visible after the next round's reset.
                    shown = live['text'].value()
                    if shown.strip():
                        live['kept'].add(shown + '\n\n')
                    live['text'].clear()
                elif data.get('kind') == 'delta':
                    live['text'].add(str(data.get('text', '')))
            if kind == 'task' and data.get('status') not in ('queued', 'running', 'waiting', 'resuming'):
                self.live.pop(str(data.get('conversation_id')), None)
            if kind == 'finished':
                self.live.pop(str(data.get('conversation_id')), None)
            self.sequence += 1
            self.events.append({'seq': self.sequence, 'kind': kind, 'data': data})
            if kind in ('confirm', 'menu'):
                self.pending[kind] = data
            elif kind in ('confirm_closed', 'menu_closed'):
                self.pending.pop(kind.split('_')[0], None)
            self.condition.notify_all()

    def status(self):
        address = tailscale_connection.local_ipv4()
        urls = []
        server = self.server
        if server:
            host, port = server.server_address
            if host == '0.0.0.0':
                try:
                    addresses = socket.gethostbyname_ex(socket.gethostname())[2]
                except OSError:
                    addresses = []
                urls = [f'http://{ip}:{port}' for ip in dict.fromkeys(addresses)
                        if not ip.startswith('127.')]
                urls.append(f'http://127.0.0.1:{port}')
            else:
                urls = [f'http://{host}:{port}']
        return {'enabled': server is not None, 'urls': urls, 'token': self.token if server else '',
                'tailscale_address': address}

    def start_tailscale(self, port=8765):
        if self.server:
            raise ValueError('Desative o acesso atual antes de mudar a rede.')
        address = tailscale_connection.local_ipv4()
        if not address:
            where = 'no Windows' if os.name == 'nt' else 'neste computador (tailscale up)'
            raise ValueError(f'Conecte o Tailscale {where}, atualize os endereços e tente novamente.')
        try:
            return self.start(host=address, port=port)
        except OSError as exc:
            raise OSError(f'Falha ao abrir a porta {port} no IP do Tailscale. '
                          'Confira se o Tailscale continua conectado e se a porta está livre.') from exc

    def start(self, host='127.0.0.1', port=8765):
        """Bind loopback unless the desktop explicitly asks for another address.

        The LAN option binds 0.0.0.0 over plain HTTP: the bearer token is
        readable by anyone who can sniff that network. Prefer Tailscale.
        """
        if self.server:
            return self.status()
        legacy = self.legacy_path
        if not self.path.exists() and legacy is not None and legacy.is_file():
            # Keep the phone paired: move the saved token out of the synced folder.
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(legacy.read_text(encoding='utf-8'), encoding='utf-8')
            try:
                legacy.unlink()
            except OSError:
                pass
        if self.path.exists():
            saved = json.loads(self.path.read_text(encoding='utf-8'))
            self.token = saved.get('token', '')
        if len(self.token) < 32:
            self.token = secrets.token_urlsafe(32)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({'token': self.token}), encoding='utf-8')
        if not self.requests:
            for saved in reversed([s for s in store.listing('setting') if s['id'].startswith('mobile-request:')][:100]):
                record = saved['request']
                if record['status'] == 'running':
                    record = {**record, 'status': 'interrupted', 'result': 'O PC reiniciou. Confira o histórico antes de continuar.'}
                self.requests[record['request_id']] = record
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def setup(self):
                super().setup()
                self.connection.settimeout(25)

            def log_message(self, *_):
                pass  # Never log credentials, conversation contents or query strings.

            def reply(self, status, data):
                body = json.dumps(data, ensure_ascii=False).encode('utf-8')
                self.send_response(status)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Connection', 'close')
                self.end_headers()
                self.close_connection = True
                self.wfile.write(body)

            def dispatch(self):
                if not owner.slots.acquire(blocking=False):
                    return self.reply(503, {'error': 'Muitas conexões. Tente novamente.'})
                try:
                    # Native client only. No cross-origin browser API, even with a token.
                    if self.headers.get('Origin') or not hmac.compare_digest(
                            self.headers.get('Authorization', '').encode(), ('Bearer ' + owner.token).encode()):
                        return self.reply(401, {'error': 'Chave de acesso inválida.'})
                    parts = urlsplit(self.path)
                    query = parse_qs(parts.query)
                    if self.command == 'POST' and parts.path == '/v2/upload':
                        if self.headers.get('Transfer-Encoding'):
                            raise ValueError('Transfer-Encoding não aceito.')
                        length = int(self.headers.get('Content-Length', '0'))
                        if not 0 < length <= FILE_LIMIT:
                            return self.reply(413, {'error': 'Envie um arquivo de até 25 MiB.'})
                        return self.reply(201, owner.features.upload(query, self.rfile, length))
                    if self.command == 'GET' and parts.path == '/v2/download':
                        with owner.features.download(query).open('rb') as source:
                            self.send_response(200)
                            self.send_header('Content-Type', 'application/octet-stream')
                            self.send_header('Content-Length', str(source.seek(0, 2)))
                            self.send_header('Cache-Control', 'no-store')
                            self.send_header('Connection', 'close')
                            self.end_headers()
                            self.close_connection = True
                            source.seek(0)
                            shutil.copyfileobj(source, self.wfile, length=65536)
                        return
                    data = {}
                    if self.command == 'POST':
                        if self.headers.get('Transfer-Encoding'):
                            raise ValueError('Transfer-Encoding não aceito.')
                        length = int(self.headers.get('Content-Length', '0'))
                        if not 0 < length <= 131072:
                            return self.reply(413, {'error': 'Pedido muito grande ou vazio.'})
                        if self.headers.get_content_type() != 'application/json':
                            return self.reply(415, {'error': 'Envie JSON.'})
                        data = json.loads(self.rfile.read(length))
                        if not isinstance(data, dict):
                            raise ValueError('Objeto JSON esperado.')
                    status, result = owner.route(self.command, parts.path, query, data)
                    if owner.server is not self.server or not hmac.compare_digest(
                            self.headers.get('Authorization', '').encode(), ('Bearer ' + owner.token).encode()):
                        return self.reply(401, {'error': 'Acesso revogado. Conecte novamente pelo PC.'})
                    self.reply(status, result)
                except (ValueError, TypeError, KeyError, UnicodeError) as exc:
                    self.reply(400, {'error': str(exc)[:500]})
                except (ConnectionError, TimeoutError):
                    pass
                except Exception:
                    try:
                        self.reply(500, {'error': 'Falha no computador. Consulte a Verna no PC.'})
                    except (ConnectionError, TimeoutError):
                        pass
                finally:
                    owner.slots.release()

            do_GET = dispatch
            do_POST = dispatch

        self.server = ThreadingHTTPServer((host, int(port)), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, name='verna-mobile', daemon=True)
        self.thread.start()
        return self.status()

    def stop(self):
        server, self.server = self.server, None
        with self.condition:
            self.condition.notify_all()
        if server:
            server.shutdown()
            server.server_close()
        return self.status()

    def rotate(self):
        with self.condition:
            self.token = secrets.token_urlsafe(32)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({'token': self.token}), encoding='utf-8')
            self.condition.notify_all()
        return self.status()

    @staticmethod
    def cid(value):
        if isinstance(value, bool) or not str(value).isdigit() or not chats.conversa_existe(int(value)):
            raise ValueError('Conversa não encontrada.')
        return int(value)

    def snapshot(self):
        # In-memory state under the lock; SQLite reads after it, so publish() (on the
        # inference thread, once per token) never waits for a phone's /v1/state.
        # The database parts are read afterwards and are at least as new as `cursor`.
        with self.condition:
            state = {'protocol': 1, 'instance': self.instance, 'cursor': self.sequence,
                     'capabilities': self.features.capabilities,
                     'pending': dict(self.pending),
                     'requests': [{k: v for k, v in r.items() if not k.startswith('_')}
                                  for r in self.requests.values()],
                     'live': {cid: {key: (part.value() if isinstance(part, _Tail) else part)
                                    for key, part in value.items()} for cid, value in self.live.items()}}
        state['conversations'] = chats.listar_conversas(limite=200)
        state['tasks'] = [{k: task.get(k) for k in ('id', 'conversation_id', 'objective', 'status')}
                          for task in store.listing('task', limit=40)]
        return state

    def route(self, method, path, query, data):
        if path.startswith('/v2/'):
            return self.features.route(method, path, query, data)
        if method == 'GET' and path == '/v1/state':
            return 200, self.snapshot()
        if method == 'GET' and path == '/v1/events':
            after = max(0, int(query.get('after', ['0'])[0]))
            with self.condition:
                if after >= self.sequence and self.server:
                    self.condition.wait(timeout=18)
                events = [e for e in self.events if e['seq'] > after]
                cursor = self.sequence
                if 'limit' in query:
                    events = events[:min(40, max(1, int(query['limit'][0])))]
                    cursor = events[-1]['seq'] if events else self.sequence
                return 200, {'instance': self.instance, 'cursor': cursor,
                             'reset': bool(self.events and after < self.events[0]['seq'] - 1),
                             'events': events}
        if method == 'GET' and path == '/v1/history':
            cid = self.cid(query.get('conversation_id', [''])[0])
            offset = query.get('offset', [None])[0]
            if offset is not None:
                offset = max(0, int(offset))
            return 200, chats.pagina_mensagens(cid, offset=offset, limite=80)
        if method == 'GET' and path == '/v1/computer':
            return 200, {'services': self.api.status_servicos(), 'models': self.api.listar_modelos()}
        if method == 'POST' and path == '/v1/conversations':
            title = str(data.get('title', 'Nova conversa')).strip()[:120]
            return 201, {'id': chats.criar_conversa(title)}
        if method == 'POST' and path == '/v1/messages':
            return self.send(data)
        if method == 'POST' and path == '/v1/cancel':
            return 200, {'ok': self.api.cancelar_modo_autonomo(self.cid(data['conversation_id']))}
        if method == 'POST' and path == '/v1/confirm':
            if type(data['accepted']) is not bool or type(data['id']) is not int:
                raise ValueError('Confirmação inválida.')
            ok = self.api.responder_confirmacao(data['id'], data['accepted'])
            return (200 if ok else 409), {'ok': ok, 'error': '' if ok else 'Confirmação expirada.'}
        if method == 'POST' and path == '/v1/menu':
            ok = self.api.responder_menu(data['id'], data.get('value'))
            return (200 if ok else 409), {'ok': ok, 'error': '' if ok else 'Pergunta expirada ou resposta inválida.'}
        if method == 'POST' and path == '/v1/model':
            # Only models already discovered on this PC can be selected remotely.
            models = self.api.listar_modelos()['models']
            if data.get('path') not in {m['path'] for m in models}:
                raise ValueError('Escolha um modelo da biblioteca do PC.')
            result = self.api.selecionar_modelo(data['path'])
            return (200 if result.get('ok') else 409), result
        return 404, {'error': 'Operação não encontrada.'}

    def send(self, data, rich=False):
        cid = self.cid(data['conversation_id'])
        text = data['text']
        key = data['request_id']
        attachment_ids = data.get('attachment_ids', []) if rich else []
        if (not isinstance(attachment_ids, list) or len(attachment_ids) > 30
                or any(not isinstance(item, str) for item in attachment_ids)):
            raise ValueError('Selecione até 30 anexos.')
        if not isinstance(text, str) or not (text.strip() or attachment_ids) or len(text) > 60000:
            raise ValueError('Escreva uma mensagem de até 60.000 caracteres.')
        if not isinstance(key, str) or not 8 <= len(key) <= 80:
            raise ValueError('Identificador do pedido inválido.')
        if type(data.get('autonomous', False)) is not bool:
            raise ValueError('Modo autônomo inválido.')
        autonomous = data.get('autonomous', False)
        deep = data.get('deep', False) if rich else False
        thinking = data.get('thinking') if rich else None
        if type(deep) is not bool:
            raise ValueError('Modo de pesquisa inválido.')
        options = [cid, text, autonomous]
        if rich:
            options.extend([attachment_ids, deep, thinking])
        digest = hashlib.sha256(json.dumps(options, ensure_ascii=False).encode()).hexdigest()
        with self.condition:
            previous = self.lookup(key) if rich else self.requests.get(key)
            if previous:
                if previous['conversation_id'] != cid or previous['_digest'] != digest:
                    raise ValueError('Identificador já utilizado para outra mensagem.')
                return 200, {k: v for k, v in previous.items() if not k.startswith('_')}
            if any(r['status'] == 'running' for r in self.requests.values()):
                return 409, {'error': 'Aguarde ou interrompa o pedido enviado pelo celular.'}
            if thinking is not None and thinking not in {o['value'] for o in self.api.obter_opcoes_nivel_thinking()}:
                raise ValueError('Nível de pensamento indisponível no modelo atual.')
            attachments = [str(self.features.uploaded(cid, item)) for item in attachment_ids]
            record = {'request_id': key, 'conversation_id': cid, 'status': 'running', '_digest': digest, '_rich': rich}
            store.save('setting', {'request': dict(record)}, 'mobile-request:' + key)
            self.requests[key] = record
            while len(self.requests) > 100:
                removed, old = self.requests.popitem(last=False)
                if not old.get('_rich'):
                    store.delete('setting', 'mobile-request:' + removed)
        accepted = {k: v for k, v in record.items() if not k.startswith('_')}

        def run():
            try:
                overrides = {'thinking': thinking} if rich else {}
                if autonomous:  # Hiro's own phone: same as starting the run on the desktop.
                    from tools import permissions
                    overrides['permission_level'] = permissions.autonomous_level(None)
                result = self.api._run_desktop_task(cid, text if text.strip() else 'Dá uma olhada nesse anexo.',
                    attachments, deep, autonomous, ui_request_id=key, origin='mobile', **overrides)
                status = 'finished'
            except Exception:
                status = 'error'
                result = 'Não foi possível concluir. Consulte a Verna no PC.'
            with self.condition:
                updated = {**record, 'status': status}
                try:
                    store.save('setting', {'request': updated}, 'mobile-request:' + key)
                finally:
                    record.update(updated)
                    event = {k: v for k, v in updated.items() if not k.startswith('_')}
                    self.publish('finished', {**event, 'result': str(result)[:30000]})
        threading.Thread(target=run, name='verna-mobile-turn', daemon=True).start()
        return 202, accepted
    def lookup(self, key):
        with self.condition:
            if key in self.requests:
                return self.requests[key]
            item = store.get('setting', 'mobile-request:' + key)
            if not item:
                return None
            record = item['request']
            return {**record, 'status': 'interrupted'} if record['status'] == 'running' else record
