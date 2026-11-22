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
your existing tools/ package and verna_core.py) — copy this file and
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
        # O core/histórico de uma conversa não aceita duas mensagens em paralelo.
        self._envio_lock = threading.Lock()
        self._core_autonomo = None
        self._core_ativo = None

        self._cores = {}  # conversation_id -> VernaCore instance
        self.conversation_id_ativa = None

        # Nível de thinking atual — aplicado a toda conversa nova criada a
        # partir de agora, e empurrado pra conversa ativa na hora (ver
        # definir_nivel_thinking) sem precisar trocar de conversa pra valer.
        self.nivel_thinking_atual = "ligado"
        self._reminder_scheduler = ReminderScheduler(self._deliver_reminder)
        self._runtime_services = RuntimeServices(PASTA_PROJETO_VERNA)
        from App.mobile_server import MobileServer
        self._mobile = MobileServer(self)
        from App.voice_tts import PiperSpeaker
        from App.voice_conversation import HandsFree
        self._voice_conversation = None  # conversation whose current turn came from voice
        self._speaker = PiperSpeaker(on_state=self._voice_state)
        self._handsfree = HandsFree(self._voice.transcribe_segment, self._voice_command, self._speaker,
                                    on_state=self._voice_state)

    def controle_celular(self, action='status'):
        """Desktop-only pairing controls; never exposed as remote RPC."""
        if action == 'start':
            return self._mobile.start(host='0.0.0.0')  # Explicit LAN opt-in from the desktop UI.
        if action == 'start_tailscale':
            return self._mobile.start_tailscale()
        if action == 'stop':
            return self._mobile.stop()
        if action == 'rotate':
            return self._mobile.rotate()
        if action != 'status':
            raise ValueError('Ação inválida.')
        return self._mobile.status()

    # --- hands-free voice -------------------------------------------------------
    def _voice_state(self, state):
        """Called from audio threads: never block them on the webview."""
        if self._window:
            payload = json.dumps(state)
            threading.Thread(target=lambda: self._window.evaluate_js(
                f'window.vernaUI.onVoiceState && window.vernaUI.onVoiceState({payload})'), daemon=True).start()

    def _voice_command(self, text):
        if not self._window:
            return
        self._voice_conversation = self.conversation_id_ativa
        self._window.evaluate_js(f'window.vernaUI.voiceSubmit({json.dumps(text)})')

    def _voice_turn_finished(self, conversation_id, answer):
        if conversation_id != self._voice_conversation:
            return
        self._voice_conversation = None
        if answer:
            self._speaker.finish(str(answer))
        self._handsfree.answer_finished()

    def configurar_voz_maos_livres(self, wake_word=None, hotkey=None, piper_voice=None):
        """Desktop UI only. Settings persist; both modes are off until enabled."""
        from tools import workspace_store
        from App import voice_tts
        saved = workspace_store.get('setting', 'handsfree') or {}
        if piper_voice is not None:
            voice_tts.download(piper_voice)
            voice = workspace_store.get('setting', 'voice') or {}
            workspace_store.save('setting', {**voice, 'piper': piper_voice}, 'voice')
        wake = saved.get('wake_word', False) if wake_word is None else bool(wake_word)
        key = saved.get('hotkey', False) if hotkey is None else bool(hotkey)
        workspace_store.save('setting', {'wake_word': wake, 'hotkey': key}, 'handsfree')
        status = self._handsfree.configure(wake, key)
        voice = workspace_store.get('setting', 'voice') or {}
        return {**status, 'piper_voice': voice.get('piper') or voice_tts.DEFAULT_VOICE,
                'voices': [{'value': v, 'label': label, 'installed': voice_tts.installed(v)} for v, label in voice_tts.VOICES]}

    def obter_nivel_permissao(self):
        """Desktop UI only: the global permission level and the available levels."""
        from tools import permissions
        return {'level': permissions.get_level(),
                'levels': [{'value': level, 'label': permissions.LABELS[level]} for level in permissions.LEVELS]}

    def definir_nivel_permissao(self, level):
        """Desktop UI only; never exposed to models or remote integrations."""
        from tools import permissions
        return {'level': permissions.set_level(level)}

    def obter_prazos(self):
        """Desktop settings only: answer time limits, their source and defaults."""
        from tools import model_config
        return model_config.timeout_settings()

    def salvar_prazos(self, values):
        """Desktop settings only; applies to the next model call."""
        from tools import model_config
        try:
            return {'ok': True, 'timeouts': model_config.save_timeouts(values)}
        except (OSError, ValueError) as exc:
            return {'ok': False, 'error': str(exc)}

    def configurar_mcp(self, action='get', config=None, server=None):
        """Desktop settings only. Models cannot edit the MCP server configuration."""
        from tools import mcp_client
        if action == 'get':
            import importlib.util
            return {'config': json.dumps(mcp_client.load_config(), ensure_ascii=False, indent=2),
                    'installed': importlib.util.find_spec('mcp') is not None}
        if action == 'save':
            return mcp_client.save_config(config)
        if action == 'test':
            result = mcp_client.request(server, 'list_tools', {})
            return {'tools': [tool['name'] for tool in result['tools']]}
        raise ValueError('Ação MCP inválida.')

    def _mobile_event(self, kind, data):
        mobile = getattr(self, '_mobile', None)
        if mobile and (mobile.server or kind in ('confirm', 'menu', 'confirm_closed', 'menu_closed')):
            mobile.publish(kind, data)

    def set_window(self, window):
        self._window = window

    def start_services(self):
        from tools import desktop_control
        # Ctrl+Alt+Esc: stop desktop input and cancel whatever task is driving it.
        desktop_control.on_panic(lambda reason: self.cancelar_modo_autonomo())
        self._start_workspace()
        self._runtime_services.start()
        self._reminder_scheduler.start()
        try:  # Restore hands-free settings (off unless the user enabled them).
            from tools import workspace_store
            saved = workspace_store.get('setting', 'handsfree') or {}
            if saved.get('wake_word') or saved.get('hotkey'):
                self._handsfree.configure(saved.get('wake_word'), saved.get('hotkey'))
        except Exception as exc:
            print(f'[voice] hands-free not started: {type(exc).__name__}: {exc}')

    def stop_services(self):
        try:
            self._handsfree.close()
            self._speaker.stop()
        except Exception:
            pass
        from tools.mcp_client import close_all
        close_all()
        if getattr(self, '_mobile', None):
            self._mobile.stop()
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
        from tools.inference_telemetry import recent
        from tools.inference_metrics import memory_snapshot
        from tools.llamacpp_backend.factory import metadata
        from tools.inference_metrics import runtime_snapshot
        runtime = runtime_snapshot()
        MODELO = metadata(None)['model']
        return {"model": MODELO, "backend": 'llamacpp',
                "engine": self._runtime_services.status().get('llamacpp', {}).get("state", "pending"),
                'requests': [r for r in recent(100) if r.get('method') == 'chat' and r.get('backend') == 'llamacpp'][:10],
                'runtime': runtime, 'memory': memory_snapshot()}

    def listar_ferramentas(self):
        from tools.registry import TOOLS
        return [{'name':t['function']['name'], 'description':t['function'].get('description','')} for t in TOOLS]

    def listar_skills(self):
        from tools.skills import catalog
        return catalog()

    def sugerir_skills(self, texto):
        """Skills whose trigger phrases match a draft, minus active and auto-activating ones."""
        from tools.skills import suggest
        core = self._cores.get(self.conversation_id_ativa)
        active = {item['name'] for item in core.active_skills()} if core else set()
        return [item for item in suggest(texto, exclude=active) if not item['auto']]

    def listar_skills_ativas(self):
        core = self._cores.get(self.conversation_id_ativa)
        return core.active_skills() if core else []

    def desativar_skill(self, nome):
        # History is edited in place; never while that conversation is generating.
        with self._state_lock:
            core = self._cores.get(self.conversation_id_ativa)
            if core is not None and core is self._core_ativo:
                return {'ok': False, 'active': core.active_skills(),
                        'error': 'Aguarde a resposta terminar para desativar a skill.'}
            released = bool(core and core._release_skill(nome))
            return {'ok': released, 'active': core.active_skills() if core else [],
                    **({} if released else {'error': f'A skill {nome} não está ativa.'})}

    def obter_configuracao_modelo(self):
        from tools.llamacpp_backend.factory import runtime_settings
        return runtime_settings()

    def salvar_configuracao_modelo(self, changes):
        if not self._envio_lock.acquire(blocking=False):
            return {'ok':False, 'error':'Aguarde a geração terminar.'}
        try:
            from tools.llamacpp_backend.factory import update_settings
            # One call carries the model choice and how it loads (changes['model'], changes['load']).
            result = update_settings(changes)
            for core in self._cores.values():
                core._json_tool_mode = core._native_safe_mode = False
                core._observacao_tokens = None
            if result.get('model_path') and (not isinstance(changes, dict) or changes.get('load', True)):
                self.aquecer_prefixo_em_segundo_plano()  # Runs once the send lock below is released.
            return {'ok':True, **result, 'thinking':opcoes_nivel_thinking()}
        except (OSError, ValueError, RuntimeError) as exc:
            return {'ok':False, 'error':str(exc)}
        finally:
            self._envio_lock.release()

    def previsualizar_configuracao_modelo(self, changes):
        """Model capabilities and launch plan for unsaved choices; never loads or saves."""
        try:
            from tools.llamacpp_backend.factory import preview_settings
            return {'ok':True, **preview_settings(changes)}
        except (OSError, ValueError, RuntimeError, UnicodeError) as exc:
            return {'ok':False, 'error':str(exc)}

    def escolher_arquivo_modelo(self, kind):
        filters = {'projector':('Projetor de visão (*.gguf)',), 'draft_model':('Modelo draft (*.gguf)',),
                   'executable':('llama-server (*.exe)',), 'backend':('Backend GPU (*.dll)',), 'embedding_model':('Modelo de embeddings (*.gguf)',)}
        if kind not in filters:
            raise ValueError('Tipo de arquivo inválido.')
        selected = self._window.create_file_dialog(webview.OPEN_DIALOG, allow_multiple=False, file_types=filters[kind])
        return str(Path(selected[0]).resolve()) if selected else None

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
            for core in self._cores.values():
                core._json_tool_mode = core._native_safe_mode = False
                core._observacao_tokens = None
            self.aquecer_prefixo_em_segundo_plano()  # Runs once the send lock below is released.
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
        directory = catalog(configuration())['directory']
        if not directory:
            raise ValueError('Escolha a pasta de modelos primeiro.')
        os.startfile(directory)
        return True

    def escolher_pasta_modelos(self):
        from tools.llamacpp_backend.factory import set_models_directory
        selected=self._window.create_file_dialog(webview.FOLDER_DIALOG)
        if not selected:return None
        set_models_directory(selected[0])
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
                on_pensamento=lambda text: self._thought_for_conversation(conversation_id, text),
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

    def aquecer_prefixo_em_segundo_plano(self):
        """Pre-read the shared prompt start so a new chat's first token comes sooner.

        Skips when no model is loaded (models load on demand; never force VRAM
        use) or when a reply is being generated. Holds the send lock while it
        runs, so a message sent meanwhile simply waits and then reuses it.
        """
        def run():
            from tools.llamacpp_backend.factory import runtime_loaded
            # Brief wait: model selection releases this lock right after starting us.
            if not runtime_loaded() or not self._envio_lock.acquire(timeout=10):
                return
            try:
                VernaCore(None, persistir=False, nivel_thinking=self.nivel_thinking_atual).aquecer_prefixo()
            except Exception as exc:  # Warm-up is an optimization only.
                print(f'[prompt warm-up] skipped: {type(exc).__name__}: {exc}')
            finally:
                self._envio_lock.release()
        threading.Thread(target=run, name='verna-prompt-warmup', daemon=True).start()

    def nova_conversa(self):
        from App.ui_session import activate
        novo_id = conversation_store.criar_conversa()
        self.conversation_id_ativa = novo_id
        activate(novo_id)
        self.aquecer_prefixo_em_segundo_plano()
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
        workspace_store.discard_conversation_undo(conversation_id)
        from tools.llamacpp_backend.prompt_cache import forget_conversation
        forget_conversation(conversation_id)  # Its KV snapshot holds the conversation's content.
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
        options = opcoes_nivel_thinking()
        if options and self.nivel_thinking_atual not in {option['value'] for option in options}:
            default = next((option for option in options if option.get('default')), options[0])
            self.definir_nivel_thinking(default['value'])
        return self.nivel_thinking_atual

    def obter_opcoes_nivel_thinking(self):
        return opcoes_nivel_thinking()

    def definir_nivel_thinking(self, nivel):
        if nivel not in NIVEIS_THINKING:
            return False
        self.nivel_thinking_atual = nivel

        # Aplica na conversa ativa imediatamente, sem precisar trocar de
        # conversa — senão o dropdown muda mas a próxima mensagem ainda
        # sairia com o nível antigo até o core ser recriado.
        core = self._cores.get(self.conversation_id_ativa)
        if core:
            core.definir_nivel_thinking(nivel)

        return True

    # --- called from JS: modo autônomo ---------------------------------------

    def enviar_mensagem_autonoma(self, texto, anexos=None, pesquisa_profunda=False, request_id=None):
        """Mesma ideia de enviar_mensagem, mas delega pro loop autônomo de
        VernaCore — bloqueia a worker thread do pywebview até a tarefa
        terminar, ser cancelada, ou travar/estourar o teto de ciclos."""
        with self._state_lock:
            conversation_id = self.conversation_id_ativa
            if conversation_id is None:
                conversation_id = conversation_store.criar_conversa()
                self.conversation_id_ativa = conversation_id

        return self._run_desktop_task(conversation_id, texto, anexos, pesquisa_profunda, True, ui_request_id=request_id)

    def cancelar_modo_autonomo(self, conversation_id=None):
        """Chamado pelo botão 'Cancelar' enquanto enviar_mensagem_autonoma
        está bloqueando a outra worker thread — só seta uma flag que o loop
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

    def _thought_for_conversation(self, conversation_id, text):
        self._mobile_event('thought', {'conversation_id': conversation_id, 'text': text})
        if conversation_id == self.conversation_id_ativa:
            self._on_pensamento(text)

    def _on_texto(self, event):
        self._mobile_event('text', event)
        if self._voice_conversation is not None and event.get('conversation_id') == self._voice_conversation:
            if event.get('kind') == 'delta':
                self._speaker.feed(str(event.get('text', '')))
            elif event.get('kind') == 'reset':
                self._speaker.reset_stream()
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
            # pywebview mais antigo, sem o enum FileDialog ainda — cai pro
            # jeito antigo (mesmo que dê o aviso de depreciação no log).
            resultado = self._window.create_file_dialog(
                webview.OPEN_DIALOG, allow_multiple=True
            )
        except Exception:
            return []

        return list(resultado) if resultado else []

    # --- called from JS: chat -----------------------------------------------

    def enviar_mensagem(self, texto, anexos=None, pesquisa_profunda=False, request_id=None):
        """Runs on pywebview's per-call worker thread, so it's safe for this
        to block on the model and, indirectly, on a confirmation modal."""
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
            # 'conversation' approves and remembers this tool/action for the conversation.
            self._confirm_result = 'conversation' if aceito == 'conversation' else bool(aceito)
            self._confirm_pending_id = None
            self._confirm_event.set()
            self._mobile_event('confirm_closed', confirm_id)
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
            if not pending or pending["id"] != menu_id or pending['event'].is_set():
                return False
            if value is not None and (not isinstance(value, str) or not value.strip() or len(value) > 10000):
                return False
            if value is not None and not pending["allow_custom"] and value not in pending["options"]:
                return False
            pending["value"] = value
            pending["event"].set()
            self._mobile_event('menu_closed', menu_id)
            return True

    def _interact(self, args, task_id=None, conversation_id=None):
        import uuid
        from tools.interaction import validate
        args = validate(args)
        options, question = args['options'], args['question']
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
                self._mobile_event('menu', payload)
                self._window.evaluate_js("window.vernaUI.onMenuNeeded(" + json.dumps(payload) + ")")
                answered = execution.wait(pending["event"], 300)
                return {"cancelled": pending["value"] is None, "answer": pending["value"], "timed_out": not answered}
            finally:
                with self._confirm_lock:
                    self._menu_pending = None
                self._mobile_event('menu_closed', pending['id'])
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
        self._mobile_event('confirm', json.loads(payload))
        self._window.evaluate_js(f"window.vernaUI.onConfirmNeeded({payload})")
        try:
            answered = execution.wait(self._confirm_event, 300)
        except execution.OperationStopped:
            with self._confirm_lock:
                self._confirm_pending_id = None
                self._confirm_result = False
            self._window.evaluate_js(f"window.vernaUI.onConfirmExpired({confirm_id})")
            self._mobile_event('confirm_closed', confirm_id)
            raise
        if not answered:
            self._mobile_event('confirm_closed', confirm_id)
            with self._confirm_lock:
                if self._confirm_pending_id == confirm_id:
                    self._confirm_pending_id = None
            self._window.evaluate_js(f"window.vernaUI.onConfirmExpired({confirm_id})")
            if task:
                workspace_store.update('task', task_id, {'status': 'running'})
            raise execution.OperationStopped('timeout')
        # The answer may have come from the phone: close the desktop dialog too.
        # The UI ignores ids it is no longer showing.
        self._window.evaluate_js(f"window.vernaUI.onConfirmExpired({confirm_id})")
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
        # Sem isso, o pywebview desliga seleção de texto nativa na webview
        # inteira (padrão é False) — não tem nada a ver com CSS/HTML.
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
