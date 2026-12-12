"""
engine.py

The window-independent half of the desktop bridge: conversation cores, model
and thinking controls, skills and task execution. The desktop Api subclasses
it and adds the window, voice, phone and reminder parts; a headless process
(the verna CLI host) runs it on its own and routes a task's approvals to a
client channel instead of a dialog.

Importing this module must never import webview.
"""

import subprocess
import threading

from App.verna_core import VernaCore, NIVEIS_THINKING, opcoes_nivel_thinking
from App.workspace_features import WorkspaceFeatures
from tools import conversation_store, action_log

ACTIVE_TASK_STATUSES = {'running', 'queued', 'waiting', 'resuming'}


class VernaEngine(WorkspaceFeatures):
    def __init__(self, headless=False):
        self.headless = headless
        self._listeners = []
        self._listeners_lock = threading.Lock()
        self._window = None
        self._init_workspace(voice=not headless)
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

    # --- lifecycle ------------------------------------------------------------

    def _start_headless(self):
        """Headless only; the desktop keeps start_services."""
        if self.headless:
            self._recover_own_tasks()

    def _stop(self):
        from tools.mcp_client import close_all
        from tools import inference_backend
        try:
            close_all()
        finally:
            try:
                inference_backend.shutdown()
            finally:
                action_log.close_session()

    def _recover_own_tasks(self):
        """Mark CLI tasks whose owning process is gone as interrupted; never touch desktop tasks."""
        from tools import workspace_store
        for task in workspace_store.listing('task', origin='cli', status=set(ACTIVE_TASK_STATUSES)):
            if task.get('origin') != 'cli' or task.get('status') not in ACTIVE_TASK_STATUSES:
                continue
            # At startup a task carrying this host's own pid is stale too (owned_by_live_process says no).
            if workspace_store.owned_by_live_process(task):
                continue
            workspace_store.update('task', task['id'], {'status': 'interrupted'})

    # --- events -----------------------------------------------------------------

    def _add_listener(self, fn):
        """Subscribe fn(kind, data) to engine events; returns an unsubscribe function."""
        with self._listeners_lock:
            self._listeners.append(fn)

        def unsubscribe():
            with self._listeners_lock:
                if fn in self._listeners:
                    self._listeners.remove(fn)
        return unsubscribe

    def _publish(self, kind, data):
        lock = getattr(self, '_listeners_lock', None)
        if lock is None:  # Built without __init__ (tests): nobody is listening.
            return
        with lock:
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(kind, data)
            except Exception as exc:  # One broken client must not stop a task.
                print(f'[engine] listener failed on {kind}: {type(exc).__name__}')  # Never log conversation text.

    # --- conversation core cache --------------------------------------------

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

    def listar_conversas(self):
        from tools.workspace_store import project_members
        links, _ = project_members(None)
        return [{**item, 'project_id': links.get(item['id'])} for item in conversation_store.listar_conversas()]

    def renomear_conversa(self, conversation_id, titulo):
        conversation_store.renomear_conversa(conversation_id, titulo)
        return self.listar_conversas()

    # --- tools and skills ---------------------------------------------------------

    def listar_ferramentas(self):
        from tools.registry import TOOLS
        return [{'name':t['function']['name'], 'description':t['function'].get('description','')} for t in TOOLS]

    def listar_skills(self):
        from tools.skills import catalog
        return catalog()

    def skills_ativas(self, conversation_id):
        core = self._cores.get(conversation_id)
        return core.active_skills() if core else []

    def alternar_skill(self, conversation_id, name, active):
        # History is edited in place; never while that conversation is generating.
        with self._state_lock:
            core = self._obter_core(conversation_id) if active else self._cores.get(conversation_id)
            if core is not None and core is self._core_ativo:
                verb = 'ativar' if active else 'desativar'
                return {'ok': False, 'active': core.active_skills(),
                        'error': f'Aguarde a resposta terminar para {verb} a skill.'}
            if active:
                try:
                    core._activate_skill(name)
                except (OSError, UnicodeError, ValueError) as exc:
                    return {'ok': False, 'active': core.active_skills(), 'error': str(exc)}
                return {'ok': True, 'active': core.active_skills()}
            released = bool(core and core._release_skill(name))
            return {'ok': released, 'active': core.active_skills() if core else [],
                    **({} if released else {'error': f'A skill {name} não está ativa.'})}

    # --- model --------------------------------------------------------------------

    def salvar_configuracao_modelo(self, changes):
        if not self._envio_lock.acquire(blocking=False):
            return {'ok':False, 'error':'Aguarde a geração terminar.'}
        try:
            from tools.llamacpp_backend.factory import update_settings
            # One call carries the model choice and how it loads (changes['model'], changes['load']).
            if isinstance(changes, dict) and self._strata_active():
                changes = {**changes, 'load': False}  # Never a second model on the GPU beside Strata.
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

    @staticmethod
    def _strata_active():
        from tools.inference_backend import name
        return name() == 'strata'

    def previsualizar_configuracao_modelo(self, changes):
        """Model capabilities and launch plan for unsaved choices; never loads or saves."""
        try:
            from tools.llamacpp_backend.factory import preview_settings
            return {'ok':True, **preview_settings(changes)}
        except (OSError, ValueError, RuntimeError, UnicodeError) as exc:
            return {'ok':False, 'error':str(exc)}

    def listar_modelos(self):
        from tools.llamacpp_backend.factory import configuration
        from tools.llamacpp_backend.model_library import catalog
        return catalog(configuration())

    def selecionar_modelo(self, path):
        if not self._envio_lock.acquire(blocking=False):
            return {'ok':False,'error':'Aguarde a geração terminar.'}
        try:
            from tools.llamacpp_backend.factory import select_model, update_settings
            # With Strata answering, only save the choice; never a second model on the GPU.
            result=update_settings({'model':path,'load':False}) if self._strata_active() else select_model(path)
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
            from tools.inference_backend import unload_model
            return {'ok':True, **unload_model()}
        except (OSError, ValueError, RuntimeError) as exc:
            return {'ok':False, 'error':str(exc)}
        finally:
            self._envio_lock.release()

    # --- inference backend (llama.cpp or Strata) ---------------------------------

    def obter_backend(self):
        from tools import inference_backend
        from tools.strata_backend import cli, factory as strata
        config = inference_backend.load_config()
        try:
            cli.locate(config['strata']['cli'])
            installed = True
        except cli.StrataError:
            installed = False
        return {'ok': True, 'backend': config['backend'],
                'strata': {'preset': config['strata']['preset'], 'url': config['strata']['url'],
                           'installed': installed, 'state': strata.runtime_settings()}}

    def listar_presets_strata(self):
        from tools.inference_backend import load_config
        from tools.strata_backend import cli
        try:
            rows = cli.presets(load_config()['strata']['cli'])
        except (cli.StrataError, OSError, subprocess.TimeoutExpired) as exc:
            return {'ok': False, 'error': str(exc), 'presets': []}
        # Never hand preset API keys to the page.
        return {'ok': True, 'presets': [{'name': row.get('name'), 'model': row.get('model'),
                                         'context': row.get('context'), 'tuned': bool(row.get('is_tuned'))}
                                        for row in rows if row.get('name')]}

    def definir_backend(self, backend, preset=None):
        if not self._envio_lock.acquire(blocking=False):
            return {'ok': False, 'error': 'Aguarde a geração terminar.'}
        try:
            from tools import inference_backend
            result = inference_backend.switch(backend, preset)
            for core in self._cores.values():
                core._json_tool_mode = core._native_safe_mode = False
                core._observacao_tokens = None
            return {'ok': True, **result}
        except (OSError, ValueError, RuntimeError) as exc:
            return {'ok': False, 'error': str(exc)}
        finally:
            self._envio_lock.release()

    # --- backend updates ----------------------------------------------------------

    def verificar_atualizacoes(self):
        """Installed and available versions; each backend reports its own error."""
        from tools import backend_updates as updates
        from tools.inference_backend import load_config
        from tools.llamacpp_backend.factory import configuration
        llama = {}
        try:
            config = configuration()
            root = updates.runtime_root(config)
            llama['builds'] = [item['build'] for item in updates.llamacpp_builds(root)]
            if config.get('executable'):
                llama['installed'] = updates.llamacpp_installed(config['executable'])
            latest = updates.llamacpp_latest()
            llama['latest'] = {key: latest[key] for key in ('build', 'tag', 'asset', 'size')}
        except (updates.UpdateError, OSError, ValueError) as exc:
            llama['error'] = str(exc)
        try:
            strata = updates.strata_check(load_config()['strata']['cli'])
        except Exception as exc:  # StrataError or UpdateError: shown on the Strata row only.
            strata = {'error': str(exc)}
        return {'ok': True, 'llamacpp': llama, 'strata': strata}

    def iniciar_atualizacao(self, kind):
        from tools import backend_updates as updates
        return updates.JOBS.start(kind, busy=self._envio_lock.locked)

    def status_atualizacao(self):
        from tools import backend_updates as updates
        return updates.JOBS.status()

    def aquecer_prefixo_em_segundo_plano(self):
        """Pre-read the shared prompt start so a new chat's first token comes sooner.

        Skips when no model is loaded (models load on demand; never force VRAM
        use) or when a reply is being generated. Holds the send lock while it
        runs, so a message sent meanwhile simply waits and then reuses it.
        """
        def run():
            from tools.inference_backend import runtime_loaded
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

    # --- thinking level -------------------------------------------------------------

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

    # --- modo autônomo / cancel -----------------------------------------------------

    def cancelar_modo_autonomo(self, conversation_id=None, request_id=None):
        """Chamado pelo botão 'Cancelar' enquanto enviar_mensagem_autonoma
        está bloqueando a outra worker thread — só seta uma flag que o loop
        confere entre ciclos.

        With request_id only that request's task is cancelled: a terminal that
        cancels (or disconnects) must not stop the desktop's or another
        client's turn in the same conversation."""
        if conversation_id is not None:
            from tools import workspace_store
            found = False
            for task in workspace_store.listing('task', conversation_id=conversation_id,
                                                status={'queued', 'running', 'waiting'}):
                if (task['conversation_id'] == conversation_id
                        and task.get('status') in {'queued', 'running', 'waiting'}
                        and (request_id is None or task.get('ui_request_id') == request_id)):
                    self._workspace_action('task_cancel', {'id': task['id']})
                    found = True
            return found if request_id is not None else True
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

    # --- events from VernaCore (worker thread) --------------------------------------

    def _thought_for_conversation(self, conversation_id, text):
        self._publish('thought', {'conversation_id': conversation_id, 'text': text})

    def _on_texto(self, event):
        self._publish('text', event)

    def _bound_tool(self, conversation_id, name, value, done):
        self._workspace_tool(conversation_id, name, value, done)

    def _bound_progress(self, conversation_id, text):
        core = self._cores.get(conversation_id)
        self._task_event(getattr(core, '_desktop_task_id', None), conversation_id, 'declared_progress', text)
        self._publish('progress', {'conversation_id': conversation_id, 'text': text})

    def _on_tool_start(self, nome, args):
        """Window rendering lives in the desktop Api."""

    def _on_tool_result(self, nome, resultado):
        """Window rendering lives in the desktop Api."""

    # --- approvals ------------------------------------------------------------------
    # Without a window there is nobody to ask: the desktop denies, exactly as its
    # own dialog code does when no window exists. Client tasks never reach these;
    # _run_desktop_task routes their approvals to the client's channel.

    def _confirm(self, nome, args):
        with self._dialog_lock:
            return self._confirm_serial(nome, args)

    def _confirm_serial(self, nome, args, task_id=None, conversation_id=None):
        return False

    def _interact(self, args, task_id=None, conversation_id=None):
        from tools.interaction import validate
        validate(args)
        return {"cancelled": True, "reason": "No active UI"}

    def responder_confirmacao(self, confirm_id, aceito):
        with self._confirm_lock:
            if confirm_id != self._confirm_pending_id:
                return False
            # 'conversation' approves and remembers this tool/action for the conversation.
            self._confirm_result = 'conversation' if aceito == 'conversation' else bool(aceito)
            self._confirm_pending_id = None
            self._confirm_event.set()
            self._publish('confirm_closed', confirm_id)
            return True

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
            self._publish('menu_closed', menu_id)
            return True
