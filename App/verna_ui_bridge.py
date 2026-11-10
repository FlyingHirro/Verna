"""
verna_ui_bridge.py

pywebview shell for Verna. Loads ui/index.html and exposes a small JS<->Python
bridge (class Api) so the frontend can send a message and receive live tool
status / confirmation prompts back while the request is in flight.

Also owns the multi-conversation sidebar: each conversation is a separate
VernaCore instance (its own historico), persisted via
tools/conversation_store.py so past conversations survive an app restart.
VernaCore instances are created lazily and cached per conversation_id.

Run with:  python verna_ui_bridge.py
Requires:  pip install pywebview
Must be run from a location where `import tools` resolves (same folder as
your existing tools/ package and verna_core.py) â€” copy this file and
verna_core.py next to your tools/ folder before running.
"""

import json
import sys
import threading
import time
import uuid
from pathlib import Path

import webview

# verna_core.py does `from tools.registry import ...`, which only works if
# the folder CONTAINING tools/ (i.e. wherever assistant.py already lives)
# is on sys.path. If this UI lives in its own separate folder, point at
# that project folder here before the import below runs.
PASTA_PROJETO_VERNA = str(Path(__file__).resolve().parent.parent)
if PASTA_PROJETO_VERNA not in sys.path:
    sys.path.insert(0, PASTA_PROJETO_VERNA)

from App.verna_core import VernaCore, NIVEIS_THINKING, opcoes_nivel_thinking
from tools import conversation_store, action_log, reminders
from tools import execution_control as execution
from App.reminder_service import ReminderScheduler, windows_toast
from App.runtime_services import RuntimeServices


from App.workspace_features import WorkspaceFeatures


class Api(WorkspaceFeatures):
    def __init__(self):
        self._window = None
        self._init_workspace()
        self._confirm_event = threading.Event()
        self._confirm_result = False
        self._confirm_lock = threading.Lock()
        self._dialog_lock = threading.Lock()
        self._menu_pending = None
        self._confirm_id = 0
        self._confirm_pending_id = None
        self._state_lock = threading.RLock()
        self._tool_ui_calls = {}
        # O core/histÃ³rico de uma conversa nÃ£o aceita duas mensagens em paralelo.
        self._envio_lock = threading.Lock()
        self._core_autonomo = None
        self._core_ativo = None

        self._cores = {}  # conversation_id -> VernaCore instance
        self.conversation_id_ativa = None

        # NÃ­vel de thinking atual â€” aplicado a toda conversa nova criada a
        # partir de agora, e empurrado pra conversa ativa na hora (ver
        # definir_nivel_thinking) sem precisar trocar de conversa pra valer.
        self.nivel_thinking_atual = "ligado"
        self._reminder_scheduler = ReminderScheduler(self._deliver_reminder)
        self._runtime_services = RuntimeServices(PASTA_PROJETO_VERNA)

    def set_window(self, window):
        self._window = window

    def start_services(self):
        self._start_workspace()
        self._runtime_services.start()
        self._reminder_scheduler.start()

    def stop_services(self):
        try:
            self._stop_workspace()
        finally:
            try:
                self._reminder_scheduler.stop()
            finally:
                try:
                    self._runtime_services.stop()
                finally:
                    action_log.close_session()

    def prepare_shutdown(self):
        self._runtime_services.prepare_shutdown()

    def status_servicos(self):
        return self._runtime_services.status()

    def status_inferencia(self):
        """Read-only snapshot; unsupported metrics are deliberately absent."""
        from App.verna_core import MODELO
        from tools.model_config import BACKEND
        from tools.ollama_telemetry import recent
        from tools.inference_metrics import memory_snapshot
        runtime = {}
        if BACKEND == 'llamacpp':
            from tools.llamacpp_backend.factory import metadata
            from tools.inference_metrics import runtime_snapshot
            runtime = runtime_snapshot()
            MODELO=metadata(None)['model']
        return {"model": MODELO, "backend": BACKEND,
                "engine": self._runtime_services.status().get(BACKEND, {}).get("state", "pending"),
                'requests': [r for r in recent(100) if r.get('method')=='chat' and r.get('backend')==BACKEND][:10],
                'runtime': runtime, 'memory': memory_snapshot()}

    def listar_ferramentas(self):
        from tools.registry import TOOLS
        return [{'name':t['function']['name'], 'description':t['function'].get('description','')} for t in TOOLS]

    def listar_modelos(self):
        from tools.llamacpp_backend.factory import configuration
        from tools.llamacpp_backend.model_library import catalog
        return catalog(configuration())

    def selecionar_modelo(self, path):
        if not self._envio_lock.acquire(blocking=False):
            return {'ok':False,'error':'Aguarde a geração terminar.'}
        try:
            from tools.llamacpp_backend.factory import select_model
            result=select_model(path)
            from tools.ollama_support import json_transport_needs_thinking
            json_transport_needs_thinking.cache_clear()
            for core in self._cores.values():core._json_tool_mode=False;core._native_safe_mode=False
            return {'ok':True,**result,'thinking':opcoes_nivel_thinking()}
        except (OSError,ValueError,RuntimeError) as exc:
            return {'ok':False,'error':str(exc)}
        finally:self._envio_lock.release()

    def descarregar_modelo(self):
        if not self._envio_lock.acquire(blocking=False):
            return {'ok':False,'error':'Aguarde a geração terminar.'}
        try:
            from tools.llamacpp_backend.factory import unload_model
            return {'ok':True, **unload_model()}
        except (OSError, ValueError, RuntimeError) as exc:
            return {'ok':False, 'error':str(exc)}
        finally:
            self._envio_lock.release()

    def abrir_pasta_modelos(self):
        from tools.llamacpp_backend.factory import configuration
        from tools.llamacpp_backend.model_library import catalog
        import os
        os.startfile(catalog(configuration())['directory'])
        return True

    def escolher_pasta_modelos(self):
        from tools.llamacpp_backend.factory import configuration
        selected=self._window.create_file_dialog(webview.FOLDER_DIALOG)
        if not selected:return None
        config=configuration()
        directory=Path(selected[0]).resolve(strict=True)
        if not directory.is_dir():raise ValueError('Escolha uma pasta.')
        import os
        target=Path(os.environ.get('VERNA_LLAMACPP_CONFIG','').strip() or Path(PASTA_PROJETO_VERNA)/'.runtime/llamacpp.json')
        # Store discovery separately; changing this folder never changes the loaded model.
        saved=json.loads(target.read_text(encoding='utf-8'))
        saved['models_directory']=str(directory)
        temporary=target.with_suffix('.tmp');temporary.write_text(json.dumps(saved,indent=2),encoding='utf-8');temporary.replace(target)
        config['models_directory']=str(directory)
        return self.listar_modelos()

    def _deliver_reminder(self, item):
        delivery = {"channels": []}
        if self._window:
            try:
                payload = json.dumps({"id": item["id"], "texto": item["texto"]}, ensure_ascii=False)
                shown = self._window.evaluate_js(f"window.vernaPanels.notify({payload})")
                if shown:
                    delivery["channels"].append("app")
            except Exception as exc:
                delivery["app_error"] = str(exc)
        try:
            windows_toast(item)
            delivery["channels"].append("windows")
        except Exception as exc:
            delivery["windows_error"] = str(exc)
        if not delivery["channels"]:
            delivery["error"] = "Não foi possível exibir a notificação. " + str(delivery)
        return delivery

    def listar_acoes(self, apenas_conversa=False, antes=None):
        return action_log.list_actions(self.conversation_id_ativa if apenas_conversa else None, antes)

    def listar_lembretes(self):
        return {"items": reminders.list_reminders(), "timezone": reminders.DEFAULT_ZONE}

    def alterar_lembrete(self, args):
        action_id = action_log.begin("reminders", args, self.conversation_id_ativa, agent="user")
        try:
            answer = reminders.run(args)
            action_log.finish(action_id, answer)
            return {"ok": True, "result": json.loads(answer)}
        except Exception as exc:
            action_log.finish(action_id, {"error": str(exc)}, status="error")
            return {"ok": False, "error": str(exc)}

    # -- conversation core cache --------------------------------------------

    def _obter_core(self, conversation_id):
        core = self._cores.get(conversation_id)
        if core is None:
            mensagens_iniciais = conversation_store.obter_mensagens(conversation_id, limite=200)
            core = VernaCore(
                conversation_id=conversation_id,
                mensagens_iniciais=mensagens_iniciais,
                on_tool_start=lambda n, a: self._bound_tool(conversation_id, n, a, False),
                on_tool_result=lambda n, r: self._bound_tool(conversation_id, n, r, True),
                confirm=self._confirm,
                interact=self._interact,
                nivel_thinking=self.nivel_thinking_atual,
                on_progresso_autonomo=lambda text: self._bound_progress(conversation_id, text),
                on_pensamento=lambda text: self._on_pensamento(text) if conversation_id == self.conversation_id_ativa else None,
                on_texto=self._on_texto,
            )
            self._cores[conversation_id] = core
        return core

    # --- called from JS: sidebar / conversation management -----------------

    def iniciar(self):
        """Called once when the frontend loads. Returns the conversation list
        and which one should open by default (most recently used, or a fresh
        one if there's no history yet)."""
        from tools import workspace_store
        from App.ui_session import load
        recovery = self._recover_ui_state()
        previous = workspace_store.get('setting', 'ui-session') or {}
        conversas = self.listar_conversas()

        if not conversas:
            novo_id = conversation_store.criar_conversa()
            self.conversation_id_ativa = novo_id
            return {
                "conversas": self.listar_conversas(),
                "ativa_id": novo_id,
                "mensagens": [],
            }

        saved_id = previous.get('conversation_id')
        self.conversation_id_ativa = saved_id if saved_id and conversation_store.conversa_existe(saved_id) else conversas[0]['id']
        return {
            "conversas": conversas,
            "ativa_id": self.conversation_id_ativa,
            **self._history_payload(self.conversation_id_ativa),
            "ui_session": load(self.conversation_id_ativa),
            "recovery": {**recovery, 'restored': self.conversation_id_ativa == saved_id},
        }

    def listar_conversas(self):
        from tools.workspace_store import project_for
        return [{**item, 'project_id': project_for(item['id'])} for item in conversation_store.listar_conversas()]

    @staticmethod
    def _history_payload(conversation_id):
        page = conversation_store.pagina_mensagens(conversation_id)
        return {'mensagens': page.pop('items'), 'history_page': page}

    def nova_conversa(self):
        from App.ui_session import activate
        novo_id = conversation_store.criar_conversa()
        self.conversation_id_ativa = novo_id
        activate(novo_id)
        return {
            "conversas": self.listar_conversas(),
            "ativa_id": novo_id,
            "mensagens": [],
        }

    def selecionar_conversa(self, conversation_id):
        from App.ui_session import load, activate
        if not conversation_store.conversa_existe(conversation_id):
            return None

        self.conversation_id_ativa = conversation_id
        activate(conversation_id)
        return {
            "ativa_id": conversation_id,
            **self._history_payload(conversation_id),
            "ui_session": load(conversation_id),
        }

    def renomear_conversa(self, conversation_id, titulo):
        conversation_store.renomear_conversa(conversation_id, titulo)
        return self.listar_conversas()

    def excluir_conversa(self, conversation_id):
        from tools import workspace_store
        if any(t['conversation_id'] == conversation_id and t.get('status') in {'running', 'queued', 'waiting', 'resuming'}
               for t in workspace_store.listing('task')):
            raise ValueError('Cancele ou aguarde as tarefas desta conversa antes de excluí-la.')
        conversation_store.excluir_conversa(conversation_id)
        self._cores.pop(conversation_id, None)

        conversas = self.listar_conversas()

        if self.conversation_id_ativa == conversation_id:
            if conversas:
                self.conversation_id_ativa = conversas[0]["id"]
            else:
                self.conversation_id_ativa = conversation_store.criar_conversa()
                conversas = self.listar_conversas()

        return {
            "conversas": conversas,
            "ativa_id": self.conversation_id_ativa,
            **self._history_payload(self.conversation_id_ativa),
        }

    # --- called from JS: thinking level --------------------------------------

    def obter_nivel_thinking(self):
        return self.nivel_thinking_atual

    def obter_opcoes_nivel_thinking(self):
        return opcoes_nivel_thinking()

    def definir_nivel_thinking(self, nivel):
        if nivel not in NIVEIS_THINKING:
            return False
        self.nivel_thinking_atual = nivel

        # Aplica na conversa ativa imediatamente, sem precisar trocar de
        # conversa â€” senÃ£o o dropdown muda mas a prÃ³xima mensagem ainda
        # sairia com o nÃ­vel antigo atÃ© o core ser recriado.
        core = self._cores.get(self.conversation_id_ativa)
        if core:
            core.definir_nivel_thinking(nivel)

        return True

    # --- called from JS: modo autÃ´nomo ---------------------------------------

    def enviar_mensagem_autonoma(self, texto, anexos=None, pesquisa_profunda=False, request_id=None):
        """Mesma ideia de enviar_mensagem, mas delega pro loop autÃ´nomo de
        VernaCore â€” bloqueia a worker thread do pywebview atÃ© a tarefa
        terminar, ser cancelada, ou travar/estourar o teto de ciclos."""
        with self._state_lock:
            conversation_id = self.conversation_id_ativa
            if conversation_id is None:
                conversation_id = conversation_store.criar_conversa()
                self.conversation_id_ativa = conversation_id

        return self._run_desktop_task(conversation_id, texto, anexos, pesquisa_profunda, True, ui_request_id=request_id)

    def cancelar_modo_autonomo(self, conversation_id=None):
        """Chamado pelo botÃ£o 'Cancelar' enquanto enviar_mensagem_autonoma
        estÃ¡ bloqueando a outra worker thread â€” sÃ³ seta uma flag que o loop
        confere entre ciclos."""
        if conversation_id is not None:
            from tools import workspace_store
            for task in workspace_store.listing('task'):
                if task['conversation_id'] == conversation_id and task.get('status') in {'queued', 'running', 'waiting'}:
                    self._workspace_action('task_cancel', {'id': task['id']})
            return True
        core = self._core_autonomo or self._core_ativo
        if core:
            core.cancelar_modo_autonomo()
        with self._confirm_lock:
            if self._menu_pending:
                self._menu_pending["value"] = None
                self._menu_pending["event"].set()
            self._confirm_result = False
            self._confirm_event.set()
        return True

    def _on_progresso_autonomo(self, texto):
        if not self._window:
            return
        payload = json.dumps({"texto": texto})
        self._window.evaluate_js(f"window.vernaUI.onProgressoAutonomo({payload})")

    def _on_pensamento(self, texto):
        if not self._window:
            return
        payload = json.dumps({"texto": texto})
        self._window.evaluate_js(f"window.vernaUI.onPensamento({payload})")

    def _on_texto(self, event):
        if self._window and event['conversation_id'] == self.conversation_id_ativa:
            self._window.evaluate_js('window.vernaUI.onTexto(' + json.dumps(event) + ')')

    # --- called from JS: attachments -----------------------------------------

    def escolher_arquivos(self):
        """Opens the native OS file picker and returns the chosen absolute
        paths. Runs on pywebview's worker thread (called from JS via
        window.pywebview.api), so blocking on the dialog here is fine."""
        if not self._window:
            return []

        try:
            resultado = self._window.create_file_dialog(
                webview.FileDialog.OPEN, allow_multiple=True
            )
        except AttributeError:
            # pywebview mais antigo, sem o enum FileDialog ainda â€” cai pro
            # jeito antigo (mesmo que dÃª o aviso de depreciaÃ§Ã£o no log).
            resultado = self._window.create_file_dialog(
                webview.OPEN_DIALOG, allow_multiple=True
            )
        except Exception:
            return []

        return list(resultado) if resultado else []

    # --- called from JS: chat -----------------------------------------------

    def enviar_mensagem(self, texto, anexos=None, pesquisa_profunda=False, request_id=None):
        """Runs on pywebview's per-call worker thread, so it's safe for this
        to block on Ollama and, indirectly, on a confirmation modal."""
        with self._state_lock:
            conversation_id = self.conversation_id_ativa
            if conversation_id is None:
                conversation_id = conversation_store.criar_conversa()
                self.conversation_id_ativa = conversation_id

        return self._run_desktop_task(conversation_id, texto, anexos, pesquisa_profunda, False, ui_request_id=request_id)

    def _bound_tool(self, conversation_id, name, value, done):
        self._workspace_tool(conversation_id, name, value, done)

    def _bound_progress(self, conversation_id, text):
        core = self._cores.get(conversation_id)
        self._task_event(getattr(core, '_desktop_task_id', None), conversation_id, 'declared_progress', text)
        if conversation_id == self.conversation_id_ativa:
            self._on_progresso_autonomo(text)

    def responder_confirmacao(self, confirm_id, aceito):
        with self._confirm_lock:
            if confirm_id != self._confirm_pending_id:
                return False
            self._confirm_result = bool(aceito)
            self._confirm_pending_id = None
            self._confirm_event.set()
            return True

    # --- called from VernaCore (worker thread) -> pushed into JS ----------

    def _on_tool_start(self, nome, args):
        if not self._window:
            return
        call = {"call_id": uuid.uuid4().hex, "started": time.monotonic()}
        with self._state_lock:
            self._tool_ui_calls.setdefault((threading.get_ident(), nome), []).append(call)
        safe_args = action_log._text(args or {})
        if len(safe_args) > 12000:
            safe_args = safe_args[:12000] + '\n[Prévia limitada; consulte o histórico de ações.]'
        payload = json.dumps({"nome": nome, "args": safe_args, "call_id": call['call_id'],
                              "conversation_id": self.conversation_id_ativa})
        self._window.evaluate_js(f"window.vernaUI.onToolStart({payload})")

    def _on_tool_result(self, nome, resultado):
        safe_result = action_log._text(resultado or '')
        print(f"[tool result] {nome}: {safe_result[:300]}")
        if not self._window:
            return
        with self._state_lock:
            key = (threading.get_ident(), nome)
            queue = self._tool_ui_calls.get(key, [])
            call = queue.pop(0) if queue else None
            if not queue:
                self._tool_ui_calls.pop(key, None)
        summary = safe_result[:12000] + ('\n[Prévia limitada; consulte o histórico de ações.]' if len(safe_result) > 12000 else '')
        browser_visual = None
        if nome == 'browser':
            try:
                from tools.browser_vision import ui_preview
                browser_visual = ui_preview(resultado)
            except Exception as exc:
                print(f'[browser preview] {type(exc).__name__}')
        payload = json.dumps({"nome": nome, "resultado": summary,
                              "browser_visual": browser_visual,
                              "status": action_log.outcome(resultado),
                              "call_id": call['call_id'] if call else None,
                              "duration": time.monotonic() - call['started'] if call else None,
                              "conversation_id": self.conversation_id_ativa})
        self._window.evaluate_js(f"window.vernaUI.onToolResult({payload})")

    def responder_menu(self, menu_id, value=None):
        with self._confirm_lock:
            pending = self._menu_pending
            if not pending or pending["id"] != menu_id:
                return False
            if value is not None and (not isinstance(value, str) or len(value) > 10000):
                return False
            if value is not None and not pending["allow_custom"] and value not in pending["options"]:
                return False
            pending["value"] = value
            pending["event"].set()
            return True

    def _interact(self, args, task_id=None, conversation_id=None):
        import uuid
        options = args.get("options")
        if not isinstance(options, list) or not 1 <= len(options) <= 12 or any(not isinstance(x, str) or not x.strip() for x in options):
            raise ValueError("options must contain 1..12 nonempty strings")
        question = str(args.get("question", "")).strip()
        if not question or len(question) > 2000 or any(len(x) > 1000 for x in options):
            raise ValueError("Invalid question or options too long")
        if not self._window:
            return {"cancelled": True, "reason": "No active UI"}
        with self._dialog_lock:
            if task_id and task_id != self._workspace_task:
                return {'cancelled': True, 'reason': 'Owning task is no longer active'}
            pending = {"id": uuid.uuid4().hex, "event": threading.Event(), "value": None,
                       "options": options, "allow_custom": args.get("allow_custom", True)}
            with self._confirm_lock:
                self._menu_pending = pending
            try:
                payload = {"id": pending["id"], "question": question, "options": options, "allow_custom": pending["allow_custom"],
                           "conversation_id": conversation_id, "task_id": task_id}
                self._window.evaluate_js("window.vernaUI.onMenuNeeded(" + json.dumps(payload) + ")")
                answered = execution.wait(pending["event"], 300)
                return {"cancelled": pending["value"] is None, "answer": pending["value"], "timed_out": not answered}
            finally:
                with self._confirm_lock:
                    self._menu_pending = None
                self._window.evaluate_js("window.vernaUI.onMenuExpired(" + json.dumps(pending["id"]) + ")")

    def _confirm(self, nome, args):
        with self._dialog_lock:
            return self._confirm_serial(nome, args)

    def _confirm_serial(self, nome, args, task_id=None, conversation_id=None):
        if not self._window:
            return False
        with self._confirm_lock:
            self._confirm_id += 1
            confirm_id = self._confirm_id
            self._confirm_pending_id = confirm_id
            self._confirm_result = False
            self._confirm_event.clear()
        from tools import workspace_store
        task_id = task_id or self._workspace_task
        task = workspace_store.get('task', task_id) if task_id else None
        if task:
            workspace_store.update('task', task_id, {'status': 'waiting'})
            self._workspace_push(task_id)
        payload = json.dumps({"id": confirm_id, "nome": nome, "args": args or {},
                              "conversation_id": task.get('conversation_id') if task else None,
                              "task_id": task_id})
        self._window.evaluate_js(f"window.vernaUI.onConfirmNeeded({payload})")
        try:
            answered = execution.wait(self._confirm_event, 300)
        except execution.OperationStopped:
            with self._confirm_lock:
                self._confirm_pending_id = None
                self._confirm_result = False
            self._window.evaluate_js(f"window.vernaUI.onConfirmExpired({confirm_id})")
            raise
        if not answered:
            with self._confirm_lock:
                if self._confirm_pending_id == confirm_id:
                    self._confirm_pending_id = None
            self._window.evaluate_js(f"window.vernaUI.onConfirmExpired({confirm_id})")
            if task:
                workspace_store.update('task', task_id, {'status': 'running'})
            raise execution.OperationStopped('timeout')
        if task:
            workspace_store.update('task', task_id, {'status': 'running'})
        with self._confirm_lock:
            return self._confirm_result


def main():
    api = Api()
    window = webview.create_window(
        "Verna",
        str(Path(__file__).resolve().parent / "ui" / "index.html"),
        js_api=api,
        width=1000,
        height=720,
        min_size=(760, 560),
        background_color="#16151A",
        # Sem isso, o pywebview desliga seleÃ§Ã£o de texto nativa na webview
        # inteira (padrÃ£o Ã© False) â€” nÃ£o tem nada a ver com CSS/HTML.
        text_select=True,
    )
    api.set_window(window)
    window.events.loaded += api.start_services
    window.events.closing += api.prepare_shutdown
    try:
        webview.start()
    finally:
        api.stop_services()


if __name__ == "__main__":
    main()
