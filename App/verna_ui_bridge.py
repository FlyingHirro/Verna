"""
verna_ui_bridge.py

pywebview shell for Verna. Loads ui/index.html and exposes a small JS<->Python
bridge (class Api) so the frontend can send a message and receive live tool
status / confirmation prompts back while the request is in flight.

Also owns the multi-conversation sidebar: each conversation is a separate
VernaCore instance (its own historico), persisted via
tools/conversation_store.py so past conversations survive an app restart.
VernaCore instances are created lazily and cached per conversation_id.

Run with:  python verna_ui_bridge.py   (bin/verna-desktop on Linux)
Requires:  pip install pywebview; on Linux also PyGObject and WebKitGTK (GTK backend)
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

from tools import conversation_store, action_log, reminders
from tools import execution_control as execution
from App.reminder_service import ReminderScheduler
from tools import desktop_os
from App.runtime_services import RuntimeServices


from App.engine import VernaEngine
from App import local_host

# Shown in the desktop (Portuguese UI) while a `verna` terminal owns the model.
CLI_OWNER_NOTICE = 'Um terminal da Verna está usando o modelo. Feche-o ou continue por lá.'
HOST_RETRY_SECONDS = 3.0


class UiPump:
    """Batches streamed UI events into one script call every few frames.

    One evaluate_js per token blocked the inference thread on a WebView2
    round trip (token speed tied to how busy the page is) and pywebview kept a
    callback entry per call for the life of the process. Events keep their
    order; consecutive text/thought deltas of the same request are merged.
    """
    INTERVAL = .04

    def __init__(self, window_getter):
        self._window = window_getter
        self._lock = threading.Lock()       # pending list
        self._send_lock = threading.Lock()  # one sender at a time keeps order
        self._pending = []
        self._wake = threading.Event()
        self._thread = None

    @staticmethod
    def _merge(last, method, payload):
        if last[0] != method:
            return False
        field = {'onTexto': 'text', 'onPensamento': 'texto'}.get(method)
        if field is None or (method == 'onTexto' and (last[1].get('kind') != 'delta' or payload.get('kind') != 'delta')):
            return False
        same = ({k: v for k, v in last[1].items() if k != field}
                == {k: v for k, v in payload.items() if k != field})
        if same:
            last[1][field] = str(last[1].get(field, '')) + str(payload.get(field, ''))
        return same

    def push(self, method, payload):
        with self._lock:
            if not (self._pending and self._merge(self._pending[-1], method, payload)):
                self._pending.append([method, dict(payload)])
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name='verna-ui-pump', daemon=True)
                self._thread.start()
        self._wake.set()

    def flush(self):
        """Send everything pending now (before a direct, order-sensitive call)."""
        with self._send_lock:
            with self._lock:
                items, self._pending = self._pending, []
            if not items:
                return
            window = self._window()
            if window is None:
                return
            script = ';'.join('try{window.vernaUI.%s(%s)}catch(e){console.error(e)}' % (m, json.dumps(p))
                              for m, p in items)
            try:
                runner = getattr(window, 'run_js', None)
                (runner or window.evaluate_js)(script)
            except Exception as exc:
                print(f'[ui] stream push failed: {type(exc).__name__}: {exc}')

    def _run(self):
        while True:
            self._wake.wait()
            time.sleep(self.INTERVAL)  # coalesce the burst
            self._wake.clear()
            self.flush()


class Api(VernaEngine):
    def __init__(self):
        super().__init__()
        # Loopback host for `verna` terminals; started in start_services.
        self._local_host = local_host.LocalHost(self, 'desktop', local_host.REGISTRATION)
        self._host_stop = threading.Event()
        self._host_retry = None
        self._reminder_scheduler = ReminderScheduler(self._deliver_reminder)
        self._runtime_services = RuntimeServices(PASTA_PROJETO_VERNA)
        from App.mobile_server import MobileServer
        self._mobile = MobileServer(self)
        self._add_listener(self._mobile_listener)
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

    def _mobile_listener(self, kind, data):
        # The phone never received declared progress; keep its event stream unchanged.
        if kind != 'progress':
            self._mobile_event(kind, data)

    def set_window(self, window):
        self._window = window

    # --- terminal host ------------------------------------------------------
    def _cli_owner_notice(self):
        """The notice while a terminal-owned engine holds the model, else None."""
        return CLI_OWNER_NOTICE if local_host.live_cli_host(local_host.REGISTRATION) else None

    def _start_local_host(self):
        try:
            self._local_host.start()
        except Exception as exc:
            print(f'[cli host] not started: {type(exc).__name__}: {exc}')
            return
        failure = None
        try:
            self._local_host.register()  # Refuses while a live terminal owner is registered.
        except Exception as exc:  # The retry thread keeps trying.
            failure = f'{type(exc).__name__}: {exc}'
            print(f'[cli host] registration failed: {failure}')
        self._host_stop.clear()
        self._host_retry = threading.Thread(target=self._keep_host_registered, args=(failure,),
                                            name='verna-host-registration', daemon=True)
        self._host_retry.start()

    def _keep_host_registered(self, failure=None):
        """Takes the registration over once a terminal owner exits; never overwrites a live one."""
        host = self._local_host
        while not self._host_stop.wait(HOST_RETRY_SECONDS):
            try:
                saved = local_host.read_registration(host.path)
                if not saved or saved.get('instance') != host.instance:
                    host.register()
                failure = None
            except Exception as exc:
                text = f'{type(exc).__name__}: {exc}'
                if text != failure:  # Once per distinct failure, not every 3 s.
                    print(f'[cli host] registration failed: {text}')
                failure = text

    def _stop_local_host(self):
        stop = getattr(self, '_host_stop', None)
        if stop is not None:
            stop.set()
        retry = getattr(self, '_host_retry', None)
        if retry is not None:
            retry.join(timeout=2)
        host = getattr(self, '_local_host', None)
        if host is not None:
            host.stop()

    def _run_desktop_task(self, conversation_id, text, attachments=None, deep=False, autonomous=False, routine_id=None,
                          resume_id=None, ui_request_id=None, thinking=None, checkpoint_id=None, permission_level=None,
                          channel=None, working_folder=None, origin='desktop'):
        # Desktop turns (and routines) yield to a terminal owner; terminal turns hosted here never do.
        if channel is None:
            notice = self._cli_owner_notice()
            if notice:
                return notice
        return super()._run_desktop_task(
            conversation_id, text, attachments, deep, autonomous, routine_id=routine_id, resume_id=resume_id,
            ui_request_id=ui_request_id, thinking=thinking, checkpoint_id=checkpoint_id,
            permission_level=permission_level, channel=channel, working_folder=working_folder, origin=origin)

    def _workspace_action(self, action, args):
        # Refused before the 'resuming' reservation, so the task never strands without an owner.
        if action == 'task_resume':
            notice = self._cli_owner_notice()
            if notice:
                raise ValueError(notice)
        return super()._workspace_action(action, args)

    def _launch_routine(self, item, event=None, permission_level=None):
        # Not run and not consumed: shown as missed, its schedule left as it was.
        notice = self._cli_owner_notice()
        if notice:
            from tools import workspace_store
            workspace_store.save('routine', {**item, 'missed': True}, item['id'])
            raise ValueError(notice)
        return super()._launch_routine(item, event, permission_level)

    def selecionar_modelo(self, path):
        notice = self._cli_owner_notice()
        if notice:
            return {'ok': False, 'error': notice}
        return super().selecionar_modelo(path)

    def salvar_configuracao_modelo(self, changes):
        # Saving without loading is fine; loading would compete with the terminal for the GPU.
        if isinstance(changes, dict) and changes.get('load', True) is not False:
            notice = self._cli_owner_notice()
            if notice and self._involves_model(changes):
                return {'ok': False, 'error': notice}
        return super().salvar_configuracao_modelo(changes)

    def definir_backend(self, backend, preset=None):
        # Switching unloads one backend and lets the other start a model: never beside a terminal owner.
        notice = self._cli_owner_notice()
        if notice:
            return {'ok': False, 'error': notice}
        return super().definir_backend(backend, preset)

    def iniciar_atualizacao(self, kind):
        # A Strata update stops the running model and starts the preset again (--stop-model --start-again).
        if kind == 'strata':
            notice = self._cli_owner_notice()
            if notice:
                return {'ok': False, 'error': notice}
        return super().iniciar_atualizacao(kind)

    @staticmethod
    def _involves_model(changes):
        if 'model' in changes:
            return bool(changes['model'])
        try:
            from tools.llamacpp_backend import factory, settings
            return bool(settings.chat_profile(factory.configuration()).get('model'))
        except Exception:
            return True  # Unknown: assume it would load.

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
        self._start_local_host()

    def stop_services(self):
        try:  # First: terminals are told the host is closing before anything else stops.
            self._stop_local_host()
        except Exception as exc:
            print(f'[cli host] stop failed: {type(exc).__name__}')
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
        from tools import inference_backend
        from tools.inference_metrics import runtime_snapshot
        runtime = runtime_snapshot()
        MODELO = inference_backend.metadata(None)['model']
        backend = inference_backend.name()
        return {"model": MODELO, "backend": backend,
                "engine": self._runtime_services.status().get(backend, {}).get("state", "pending"),
                'requests': [r for r in recent(100) if r.get('method') == 'chat' and r.get('backend') == backend][:10],
                'runtime': runtime, 'memory': memory_snapshot()}

    def sugerir_skills(self, texto):
        """Skills whose trigger phrases match a draft, minus active and auto-activating ones."""
        from tools.skills import suggest
        core = self._cores.get(self.conversation_id_ativa)
        active = {item['name'] for item in core.active_skills()} if core else set()
        return [item for item in suggest(texto, exclude=active) if not item['auto']]

    def listar_skills_ativas(self):
        return self.skills_ativas(self.conversation_id_ativa)

    def desativar_skill(self, nome):
        return self.alternar_skill(self.conversation_id_ativa, nome, False)

    def obter_configuracao_modelo(self):
        from tools.llamacpp_backend.factory import runtime_settings
        return runtime_settings()

    def escolher_arquivo_modelo(self, kind):
        filters = desktop_os.file_types(kind)
        if filters is None:
            raise ValueError('Tipo de arquivo inválido.')
        selected = self._window.create_file_dialog(webview.OPEN_DIALOG, allow_multiple=False, file_types=filters)
        return str(Path(selected[0]).resolve()) if selected else None

    def abrir_pasta_modelos(self):
        from tools.llamacpp_backend.factory import configuration
        from tools.llamacpp_backend.model_library import catalog
        directory = catalog(configuration())['directory']
        if not directory:
            raise ValueError('Escolha a pasta de modelos primeiro.')
        desktop_os.open_path(directory)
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
        try:  # 'windows' on Windows (toast), 'desktop' on Linux (freedesktop notification).
            delivery["channels"].append(desktop_os.notify(item))
        except Exception as exc:
            delivery["system_error" if not desktop_os.WINDOWS else "windows_error"] = str(exc)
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

    @staticmethod
    def _history_payload(conversation_id):
        page = conversation_store.pagina_mensagens(conversation_id)
        return {'mensagens': page.pop('items'), 'history_page': page}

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

    def excluir_conversa(self, conversation_id):
        from tools import workspace_store
        if workspace_store.listing('task', limit=1, conversation_id=conversation_id,
                                   status={'running', 'queued', 'waiting', 'resuming'}):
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

        from tools import permissions
        return self._run_desktop_task(conversation_id, texto, anexos, pesquisa_profunda, True, ui_request_id=request_id,
                                      permission_level=permissions.autonomous_level(None))

    def _stream_pump(self):
        pump = self.__dict__.get('_ui_pump')
        if pump is None:
            pump = self.__dict__.setdefault('_ui_pump', UiPump(lambda: getattr(self, '_window', None)))
        return pump

    def _stream_identity(self, conversation_id):
        """Which request a thought/progress event belongs to, so the page can drop
        events of another client's turn in the conversation it shows."""
        core = self._cores.get(conversation_id) if conversation_id is not None else None
        identity = {'conversation_id': conversation_id}
        request = getattr(core, '_ui_request_id', None)
        if request is not None:
            identity['ui_request_id'] = request
        return identity

    def _on_progresso_autonomo(self, texto, conversation_id=None):
        if not self._window:
            return
        self._stream_pump().push('onProgressoAutonomo', {"texto": texto, **self._stream_identity(conversation_id)})

    def _on_pensamento(self, texto, conversation_id=None):
        if not self._window:
            return
        self._stream_pump().push('onPensamento', {"texto": texto, **self._stream_identity(conversation_id)})

    def _thought_for_conversation(self, conversation_id, text):
        super()._thought_for_conversation(conversation_id, text)
        if conversation_id == self.conversation_id_ativa:
            self._on_pensamento(text, conversation_id)

    def _on_texto(self, event):
        super()._on_texto(event)
        if self._voice_conversation is not None and event.get('conversation_id') == self._voice_conversation:
            if event.get('kind') == 'delta':
                self._speaker.feed(str(event.get('text', '')))
            elif event.get('kind') == 'reset':
                self._speaker.reset_stream()
        if self._window and event['conversation_id'] == self.conversation_id_ativa:
            self._stream_pump().push('onTexto', event)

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

    def _bound_progress(self, conversation_id, text):
        super()._bound_progress(conversation_id, text)
        if conversation_id == self.conversation_id_ativa:
            self._on_progresso_autonomo(text, conversation_id)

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
        self._stream_pump().flush()  # Streamed text before this call reaches the page first.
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
        self._stream_pump().flush()
        self._window.evaluate_js(f"window.vernaUI.onToolResult({payload})")

    def _settle_tool_ui_call(self, nome, resultado):
        """Finish a card whose result arrives after its conversation left the screen."""
        with self._state_lock:
            key = (threading.get_ident(), nome)
            queue = self._tool_ui_calls.get(key, [])
            call = queue.pop(0) if queue else None
            if not queue:
                self._tool_ui_calls.pop(key, None)
        if call is None or not self._window:
            return
        payload = json.dumps({"nome": nome, "resultado": action_log._text(resultado or '')[:2000],
                              "status": action_log.outcome(resultado), "call_id": call['call_id'],
                              "duration": time.monotonic() - call['started']})
        self._stream_pump().flush()
        self._window.evaluate_js(f"window.vernaExperience && window.vernaExperience.toolResult({payload})")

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
    options = {}
    if not desktop_os.WINDOWS:
        options = _linux_window_options()
    try:
        webview.start(**options)
    finally:
        api.stop_services()


def _linux_window_options():
    """GTK + WebKitGTK; the window's app id 'verna' matches verna.desktop (icon, taskbar grouping)."""
    try:
        from gi.repository import GLib
    except ImportError:
        raise SystemExit('The desktop window needs PyGObject and WebKitGTK. On Arch: '
                         'sudo pacman -S python-gobject webkit2gtk-4.1, then '
                         '.venv/bin/python -m pip install -r requirements.txt (see README, Linux).')
    GLib.set_prgname('verna')
    GLib.set_application_name('Verna')
    return {'gui': 'gtk', 'icon': str(desktop_os.ICON)}


if __name__ == "__main__":
    main()
