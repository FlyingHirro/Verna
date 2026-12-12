"""VernaEngine: the window-independent half of the desktop bridge."""
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from App import cli_sessions
from tools import conversation_store as chats, workspace_store as store, action_log

DEAD_PID = 2 ** 22 + 7


class FakeCore:
    """Stands in for VernaCore: asks for one approval and answers with the decision."""
    instances = []

    def __init__(self, conversation_id=None, mensagens_iniciais=None, **kwargs):
        self.conversation_id = conversation_id
        self._confirm = kwargs.get('confirm')
        self._interact = kwargs.get('interact')
        self._cancelar_autonomo = threading.Event()
        self._turn_outcome = {'status': 'completed'}
        self._session_folder = None
        self.nivel_thinking = kwargs.get('nivel_thinking')
        self.seen = {}
        FakeCore.instances.append(self)

    def definir_nivel_thinking(self, level):
        self.nivel_thinking = level

    def cancelar_modo_autonomo(self):
        self._cancelar_autonomo.set()

    def enviar_mensagem(self, text, anexos=None, pesquisa_profunda=False, **kwargs):
        self.seen['session_folder'] = self._session_folder
        decision = self._confirm('write_file', {'path': 'demo.txt'})
        self.seen['decision'] = decision
        return f'decision={decision}'

    enviar_mensagem_autonoma = enviar_mensagem


class EngineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for module, filename in ((chats, 'chats.db'), (store, 'workspace.db'), (action_log, 'actions.db')):
            p = patch.object(module, 'DB_PATH', self.root / filename)
            p.start()
            self.addCleanup(p.stop)
        p = patch('App.engine.VernaCore', FakeCore)
        p.start()
        self.addCleanup(p.stop)
        FakeCore.instances = []
        from App.engine import VernaEngine
        self.engine = VernaEngine(headless=True)
        self.cid = chats.criar_conversa('Engine')

    def test_completed_unopened_routine_releases_only_its_own_core(self):
        other = chats.criar_conversa('Open')
        self.engine.conversation_id_ativa = other
        opened = self.engine._obter_core(other)
        with patch.object(self.engine, '_confirm_task', return_value=True), \
             patch('tools.desktop_os.notify'):
            self.engine._run_desktop_task(self.cid, 'Scheduled', autonomous=True, routine_id='routine')
        self.assertNotIn(self.cid, self.engine._cores)
        self.assertIs(self.engine._cores[other], opened)
        self.assertEqual(store.listing('task', conversation_id=self.cid)[0]['status'], 'completed')

    def test_conversations_use_one_bulk_project_lookup(self):
        project = store.save('project', {'name': 'Project'})
        store.assign(self.cid, project['id'])
        other = chats.criar_conversa('Other')
        with patch.object(store, 'project_members', wraps=store.project_members) as lookup, \
             patch.object(store, 'project_for', side_effect=AssertionError('unexpected lookup')):
            rows = self.engine.listar_conversas()
        lookup.assert_called_once_with(None)
        self.assertEqual({row['id']: row['project_id'] for row in rows}, {self.cid: project['id'], other: None})

    def test_headless_engine_has_no_window_or_scheduler(self):
        self.engine._start_headless()
        self.assertIsNone(self.engine._window)
        self.assertIsNone(self.engine._workspace_thread)
        self.assertIsNone(self.engine._event_triggers)
        for name in ('_reminder_scheduler', '_runtime_services', '_mobile', '_speaker', '_handsfree'):
            self.assertFalse(hasattr(self.engine, name), name)

    def test_headless_engine_has_no_voice(self):
        self.assertIsNone(self.engine._voice)
        with patch('App.workspace_features.VoiceService') as voice:
            from App.engine import VernaEngine
            VernaEngine(headless=True)
        voice.assert_not_called()
        self.engine._stop_workspace()  # Shutting down without voice is fine.

    def test_engine_import_does_not_load_webview(self):
        code = 'import sys, App.engine; print("webview" in sys.modules)'
        result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=120,
                                cwd=str(Path(__file__).resolve().parent.parent))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip().splitlines()[-1], 'False')

    def test_listener_receives_published_events_and_unsubscribes(self):
        seen = []
        unsubscribe = self.engine._add_listener(lambda kind, data: seen.append((kind, data)))
        self.engine._add_listener(Mock(side_effect=RuntimeError('secret conversation text')))
        with patch('builtins.print') as log:
            self.engine._publish('progress', {'conversation_id': 1, 'text': 'a'})
        self.assertEqual(seen, [('progress', {'conversation_id': 1, 'text': 'a'})])
        logged = ' '.join(str(c.args) for c in log.call_args_list)
        self.assertIn('RuntimeError', logged)
        self.assertNotIn('secret', logged)  # Never log conversation text.
        unsubscribe()
        with patch('builtins.print'):
            self.engine._publish('progress', {'conversation_id': 1, 'text': 'b'})
        self.assertEqual(len(seen), 1)
        unsubscribe()  # Repeatable.

    def test_core_events_are_published_with_conversation_id(self):
        seen = []
        self.engine._add_listener(lambda kind, data: seen.append((kind, data)))
        self.engine._on_texto({'conversation_id': self.cid, 'kind': 'delta', 'text': 'Oi'})
        self.engine._thought_for_conversation(self.cid, 'hmm')
        self.engine._bound_progress(self.cid, 'step 1')
        self.assertEqual(seen, [('text', {'conversation_id': self.cid, 'kind': 'delta', 'text': 'Oi'}),
                                ('thought', {'conversation_id': self.cid, 'text': 'hmm'}),
                                ('progress', {'conversation_id': self.cid, 'text': 'step 1'})])

    def test_channel_routes_confirm_to_client(self):
        channel = Mock()
        channel.confirm.side_effect = lambda task_id, cid, name, args: (
            self.assertEqual(store.get('task', task_id)['status'], 'waiting') or 'conversation')
        events = []
        self.engine._add_listener(lambda kind, data: events.append((kind, data)))
        with patch.object(self.engine, '_confirm_serial') as desktop:
            answer = self.engine._run_desktop_task(self.cid, 'x', channel=channel)
        desktop.assert_not_called()
        task = store.listing('task')[0]
        channel.confirm.assert_called_once_with(task['id'], self.cid, 'write_file', {'path': 'demo.txt'})
        self.assertEqual(FakeCore.instances[0].seen['decision'], 'conversation')
        self.assertEqual(answer, 'decision=conversation')
        self.assertEqual(task['status'], 'completed')
        statuses = [d['status'] for k, d in events if k == 'task']
        self.assertIn('waiting', statuses)
        self.assertTrue(all(d['task_id'] == task['id'] and d['conversation_id'] == self.cid
                            for k, d in events if k == 'task'))

    def test_channel_routes_interact_to_client(self):
        channel = Mock()
        channel.interact.return_value = {'cancelled': False, 'answer': 'A', 'timed_out': False}

        def ask(text, **kwargs):
            core = FakeCore.instances[0]
            return core._interact({'question': 'Q?'})
        with patch.object(FakeCore, 'enviar_mensagem', side_effect=ask, autospec=False):
            answer = self.engine._run_desktop_task(self.cid, 'x', channel=channel)
        task = store.listing('task')[0]
        channel.interact.assert_called_once_with(task['id'], self.cid, {'question': 'Q?'})
        self.assertEqual(answer['answer'], 'A')

    def test_channel_guard_after_task_end(self):
        channel = Mock()
        captured = {}

        def grab(text, **kwargs):
            core = FakeCore.instances[0]
            captured['confirm'], captured['interact'] = core._confirm, core._interact
            return 'done'
        with patch.object(FakeCore, 'enviar_mensagem', side_effect=grab):
            self.engine._run_desktop_task(self.cid, 'x', channel=channel)
        task = store.listing('task')[0]
        # The task has ended: a late approval request must not reach the client.
        self.assertIs(captured['confirm']('write_file', {'path': 'late.txt'}), False)
        self.assertEqual(captured['interact']({'question': 'Q?'}),
                         {'cancelled': True, 'reason': 'Owning task is no longer active'})
        channel.confirm.assert_not_called()
        channel.interact.assert_not_called()
        self.assertEqual(store.get('task', task['id'])['status'], 'completed')

    def test_without_channel_headless_confirm_is_denied(self):
        answer = self.engine._run_desktop_task(self.cid, 'x')
        self.assertEqual(answer, 'decision=False')

    def test_working_folder_reaches_core(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.engine._run_desktop_task(self.cid, 'x', channel=Mock(confirm=Mock(return_value=True)),
                                          working_folder=tmp)
            self.assertEqual(FakeCore.instances[0].seen['session_folder'], cli_sessions.normalize(tmp))
        with tempfile.TemporaryDirectory() as tmp2:
            cli_sessions.bind(self.cid, tmp2)
            self.engine._run_desktop_task(self.cid, 'x', channel=Mock(confirm=Mock(return_value=True)))
            self.assertEqual(FakeCore.instances[0].seen['session_folder'], cli_sessions.normalize(tmp2))

    def test_tool_events_carry_result_status(self):
        events = []
        self.engine._add_listener(lambda kind, data: events.append((kind, data)))
        failure = '{"result_version": 1, "ok": false, "status": "error", "data": "x", "error": {"code": "error", "message": "denied", "retryable": null}}'

        def run_tools(text, **kwargs):
            core = FakeCore.instances[0]
            core._on_tool_start('run_command', {'command': 'dir'})
            core._on_tool_result('run_command', failure)
            core._on_tool_start('file_ops', {'action': 'read', 'path': 'a.txt'})
            core._on_tool_result('file_ops', 'contents')
            return 'done'

        with patch.object(FakeCore, 'enviar_mensagem', side_effect=run_tools):
            self.engine._run_desktop_task(self.cid, 'x', channel=Mock())
        tools = [d for k, d in events if k == 'tool']
        self.assertEqual([(d['name'], d['done'], d.get('status')) for d in tools],
                         [('run_command', False, None), ('run_command', True, 'error'),
                          ('file_ops', False, None), ('file_ops', True, 'returned')])
        self.assertEqual(set(tools[0]), {'conversation_id', 'name', 'done', 'detail'})  # Start payload unchanged.

    def test_task_events_carry_request_id_and_queue_position(self):
        events = []
        self.engine._add_listener(lambda kind, data: events.append((kind, data)))
        self.engine._run_desktop_task(self.cid, 'x', channel=Mock(confirm=Mock(return_value=True)), ui_request_id='r1')
        task = store.listing('task')[0]
        self.assertEqual(task['ui_request_id'], 'r1')
        published = [d for k, d in events if k == 'task']
        self.assertTrue(published and all(d['ui_request_id'] == 'r1' for d in published))
        self.assertEqual(published[0]['queued_behind'], 0)
        store.update('task', task['id'], {'status': 'queued'})
        self.engine._task_queue[:] = ['running-task']  # Another request holds the engine.
        events.clear()
        self.engine._workspace_push(task['id'])
        self.assertEqual(events[-1][1]['queued_behind'], 1)
        self.engine._task_queue[:] = ['running-task', task['id']]
        self.engine._workspace_push(task['id'])
        self.assertEqual(events[-1][1]['queued_behind'], 1)
        self.engine._task_queue.clear()

    def test_client_task_early_cancel_and_internal_error_are_english(self):
        self.engine._workspace_stop.set()
        try:
            self.assertEqual(self.engine._run_desktop_task(self.cid, 'x', channel=Mock(), ui_request_id='r1'),
                             'The task was cancelled before it started.')
            self.assertEqual(self.engine._run_desktop_task(self.cid, 'y'), 'Tarefa cancelada antes de iniciar.')
        finally:
            self.engine._workspace_stop.clear()
        with patch.object(FakeCore, 'enviar_mensagem', side_effect=RuntimeError('boom')):
            self.assertEqual(self.engine._run_desktop_task(self.cid, 'z', channel=Mock(), ui_request_id='r2'),
                             'Internal error: RuntimeError: boom')
            self.assertEqual(self.engine._run_desktop_task(self.cid, 'w'), '(erro interno: RuntimeError: boom)')
        tasks = {t.get('ui_request_id'): t for t in store.listing('task')}
        self.assertEqual(tasks['r1']['status'], 'cancelled')
        self.assertEqual(tasks['r2']['status'], 'error')
        # The host learns how each terminal request ended; desktop requests are not kept.
        self.assertEqual(self.engine._request_statuses, {'r1': {'status': 'cancelled', 'reason': '', 'ledger': None},
                                                         'r2': {'status': 'error', 'reason': '', 'ledger': None}})

    def test_queued_task_cancelled_leaves_the_queue_without_waiting(self):
        self.engine._task_queue[:] = ['running-task']  # Another request holds the engine.
        result = {}
        worker = threading.Thread(target=lambda: result.update(answer=self.engine._run_desktop_task(
            self.cid, 'queued', channel=Mock(), ui_request_id='q1')))
        worker.start()
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not any(t.get('ui_request_id') == 'q1' for t in store.listing('task')):
                time.sleep(.02)
            task = next(t for t in store.listing('task') if t.get('ui_request_id') == 'q1')
            store.update('task', task['id'], {'status': 'cancelled'})
            worker.join(3)
            self.assertFalse(worker.is_alive(), 'cancelled task kept waiting behind the running one')
            self.assertEqual(result['answer'], 'The task was cancelled before it started.')
            self.assertEqual(self.engine._task_queue, ['running-task'])
        finally:
            self.engine._task_queue.clear()
            worker.join(5)

    def test_cancel_by_request_leaves_other_turns_in_the_conversation(self):
        mine = store.save('task', {'conversation_id': self.cid, 'status': 'queued', 'ui_request_id': 'mine'})
        other = store.save('task', {'conversation_id': self.cid, 'status': 'running', 'ui_request_id': 'desktop'})
        with patch.object(self.engine, '_workspace_action') as action:
            self.assertTrue(self.engine.cancelar_modo_autonomo(self.cid, request_id='mine'))
            self.assertFalse(self.engine.cancelar_modo_autonomo(self.cid, request_id='gone'))
        action.assert_called_once_with('task_cancel', {'id': mine['id']})
        self.assertNotEqual(mine['id'], other['id'])

    def test_task_records_owner_pid_and_origin(self):
        self.engine._run_desktop_task(self.cid, 'x', channel=Mock(confirm=Mock(return_value=True)), origin='cli')
        self.engine._run_desktop_task(self.cid, 'y')
        tasks = {t['objective']: t for t in store.listing('task')}
        self.assertEqual(tasks['x']['owner_pid'], os.getpid())
        self.assertEqual(tasks['x']['origin'], 'cli')
        self.assertEqual(tasks['y']['origin'], 'desktop')
        self.assertEqual(tasks['y']['owner_pid'], os.getpid())

    def test_interrupt_stale_skips_live_other_owner(self):
        store.save('task', {'status': 'running', 'owner_pid': os.getppid(), 'started': time.time()}, 'live')
        store.save('task', {'status': 'running', 'owner_pid': DEAD_PID}, 'dead')
        store.save('task', {'status': 'waiting', 'owner_pid': os.getpid()}, 'mine')
        store.save('task', {'status': 'queued'}, 'legacy')
        store.interrupt_stale()
        self.assertEqual(store.get('task', 'live')['status'], 'running')
        for task_id in ('dead', 'mine', 'legacy'):
            self.assertEqual(store.get('task', task_id)['status'], 'interrupted', task_id)
        store.interrupt_stale(skip_live_owners=False)
        self.assertEqual(store.get('task', 'live')['status'], 'interrupted')

    def test_owned_by_live_process_rejects_reused_pid(self):
        import psutil
        parent = os.getppid()
        born = psutil.Process(parent).create_time()
        self.assertTrue(store.owned_by_live_process({'owner_pid': parent, 'started': born + 1}))
        # The pid is alive but the process was created after the task started: a reused pid.
        self.assertFalse(store.owned_by_live_process({'owner_pid': parent, 'started': born - 60}))
        self.assertFalse(store.owned_by_live_process({'owner_pid': DEAD_PID, 'started': born + 1}))
        self.assertFalse(store.owned_by_live_process({'owner_pid': os.getpid(), 'started': born + 1}))
        with patch('psutil.Process', side_effect=psutil.AccessDenied(parent)):
            self.assertFalse(store.owned_by_live_process({'owner_pid': parent, 'started': born + 1}))
        store.save('task', {'status': 'running', 'owner_pid': parent, 'started': born - 60}, 'reused')
        store.interrupt_stale()
        self.assertEqual(store.get('task', 'reused')['status'], 'interrupted')

    def test_desktop_recovery_leaves_live_cli_tasks_alone(self):
        from App.ui_session import recover
        store.save('task', {'status': 'running', 'owner_pid': os.getppid(), 'origin': 'cli', 'started': time.time(),
                            'conversation_id': self.cid, 'objective': 'x'}, 'live')
        store.save('task', {'status': 'running', 'conversation_id': self.cid, 'objective': 'x'}, 'old')
        result = recover()
        self.assertEqual([op['task_id'] for op in result['operations']], ['old'])
        self.assertEqual(store.get('task', 'live')['status'], 'running')
        self.assertEqual(store.get('task', 'old')['status'], 'interrupted')

    def test_recover_own_tasks_only_touches_dead_cli_tasks(self):
        store.save('task', {'status': 'running', 'origin': 'cli', 'owner_pid': DEAD_PID}, 'cli-dead')
        store.save('task', {'status': 'waiting', 'origin': 'cli', 'owner_pid': os.getppid(), 'started': time.time()}, 'cli-live')
        store.save('task', {'status': 'running', 'origin': 'cli', 'owner_pid': os.getpid(), 'started': time.time()}, 'cli-own')
        store.save('task', {'status': 'running', 'origin': 'desktop', 'owner_pid': DEAD_PID}, 'desktop-dead')
        store.save('task', {'status': 'running', 'owner_pid': DEAD_PID}, 'no-origin')
        store.save('task', {'status': 'completed', 'origin': 'cli', 'owner_pid': DEAD_PID}, 'cli-done')
        self.engine._start_headless()
        self.assertEqual(store.get('task', 'cli-dead')['status'], 'interrupted')
        self.assertEqual(store.get('task', 'cli-live')['status'], 'waiting')
        self.assertEqual(store.get('task', 'cli-own')['status'], 'interrupted')  # Host's own pid at startup is stale.
        self.assertEqual(store.get('task', 'desktop-dead')['status'], 'running')
        self.assertEqual(store.get('task', 'no-origin')['status'], 'running')
        self.assertEqual(store.get('task', 'cli-done')['status'], 'completed')

    def test_conversation_scoped_skill_toggle_refuses_mid_reply(self):
        core = self.engine._obter_core(self.cid)
        core.active_skills = Mock(return_value=[{'name': 'example', 'description': 'd'}])
        core._activate_skill = Mock()
        core._release_skill = Mock(return_value=True)
        self.assertEqual(self.engine.skills_ativas(self.cid), [{'name': 'example', 'description': 'd'}])
        self.assertEqual(self.engine.skills_ativas(self.cid + 99), [])
        self.engine._core_ativo = core
        refused = self.engine.alternar_skill(self.cid, 'example', False)
        self.assertFalse(refused['ok'])
        self.assertIn('error', refused)
        core._release_skill.assert_not_called()
        self.engine._core_ativo = None
        self.assertTrue(self.engine.alternar_skill(self.cid, 'example', True)['ok'])
        core._activate_skill.assert_called_once_with('example')
        self.assertTrue(self.engine.alternar_skill(self.cid, 'example', False)['ok'])
        core._release_skill.assert_called_once_with('example')
        core._activate_skill.side_effect = ValueError('Skill desconhecida')
        failed = self.engine.alternar_skill(self.cid, 'missing', True)
        self.assertEqual((failed['ok'], failed['error']), (False, 'Skill desconhecida'))

    def test_engine_definir_backend_refuses_when_send_lock_held(self):
        with patch('tools.inference_backend.switch') as switch:
            self.engine._envio_lock.acquire()
            try:
                result = self.engine.definir_backend('strata', 'Office')
            finally:
                self.engine._envio_lock.release()
            self.assertEqual(result, {'ok': False, 'error': 'Aguarde a geração terminar.'})
            switch.assert_not_called()
            switch.return_value = {'backend': 'strata', 'preset': 'Office'}
            self.assertEqual(self.engine.definir_backend('strata', 'Office'),
                             {'ok': True, 'backend': 'strata', 'preset': 'Office'})

    def test_engine_lists_strata_presets_and_reports_backend(self):
        presets = [{'name': 'Office', 'model': 'qwen', 'context': 131072, 'is_tuned': True, 'api_key': 'x'}]
        with patch('tools.strata_backend.cli.presets', return_value=presets):
            listed = self.engine.listar_presets_strata()
        self.assertEqual(listed, {'ok': True, 'presets': [{'name': 'Office', 'model': 'qwen', 'context': 131072, 'tuned': True}]})
        from tools.strata_backend.cli import StrataError
        with patch('tools.strata_backend.cli.presets', side_effect=StrataError('Strata não encontrado.')):
            self.assertEqual(self.engine.listar_presets_strata(), {'ok': False, 'error': 'Strata não encontrado.', 'presets': []})
        import subprocess
        for failure in (PermissionError('denied'), subprocess.TimeoutExpired('strata.cmd', 30)):
            with patch('tools.strata_backend.cli.presets', side_effect=failure):
                listed = self.engine.listar_presets_strata()
            self.assertEqual((listed['ok'], listed['presets']), (False, []))  # The host shows STRATA_LIST_ERROR.
        with patch('tools.strata_backend.cli.locate', return_value='strata.cmd'):
            backend = self.engine.obter_backend()
        self.assertEqual((backend['ok'], backend['backend'], backend['strata']['installed']), (True, 'llamacpp', True))
        self.assertIn('state', backend['strata']['state'])

    def test_verificar_atualizacoes_reports_each_side_independently(self):
        from tools import backend_updates as updates
        with patch('tools.llamacpp_backend.factory.configuration', return_value={'executable': 'C:/r/llamacpp-rocm-b1/llama-server.exe'}), \
             patch.object(updates, 'llamacpp_installed', return_value={'build': 12623, 'commit': 'e6d'}), \
             patch.object(updates, 'llamacpp_latest', return_value={'build': 12638, 'tag': 'b12638', 'asset': 'a.zip', 'url': 'u', 'size': 1, 'sha256': 'x'}), \
             patch.object(updates, 'llamacpp_builds', return_value=[{'build': 12623}]), \
             patch.object(updates, 'strata_check', side_effect=updates.UpdateError('Strata não encontrado.')):
            result = self.engine.verificar_atualizacoes()
        self.assertTrue(result['ok'])
        self.assertEqual(result['llamacpp']['installed'], {'build': 12623, 'commit': 'e6d'})
        self.assertEqual(result['llamacpp']['latest']['build'], 12638)
        self.assertNotIn('url', result['llamacpp']['latest'])
        self.assertEqual(result['llamacpp']['builds'], [12623])
        self.assertEqual(result['strata'], {'error': 'Strata não encontrado.'})

    def test_iniciar_atualizacao_refuses_mid_reply(self):
        from tools import backend_updates as updates
        with patch.object(updates.JOBS, 'start', wraps=updates.JOBS.start) as start, \
             patch.object(updates, '_run_strata'):
            self.engine._envio_lock.acquire()
            try:
                result = self.engine.iniciar_atualizacao('strata')
            finally:
                self.engine._envio_lock.release()
        self.assertEqual(result, {'ok': False, 'error': 'Aguarde a geração terminar antes de atualizar.'})
        start.assert_called_once()
        self.assertIn('state', self.engine.status_atualizacao())

    def test_llama_settings_never_load_a_chat_model_while_strata_is_active(self):
        with patch('tools.inference_backend.name', return_value='strata'), \
             patch('tools.llamacpp_backend.factory.update_settings', return_value={}) as update, \
             patch('tools.llamacpp_backend.factory.select_model') as select:
            self.assertTrue(self.engine.salvar_configuracao_modelo({'embedding_model': 'C:/m/e.gguf', 'load': True})['ok'])
            self.assertTrue(self.engine.selecionar_modelo('C:/m/chat.gguf')['ok'])
        self.assertEqual(update.call_args_list[0].args[0], {'embedding_model': 'C:/m/e.gguf', 'load': False})
        self.assertEqual(update.call_args_list[1].args[0], {'model': 'C:/m/chat.gguf', 'load': False})
        select.assert_not_called()

    def test_llama_settings_still_load_with_llamacpp_active(self):
        with patch('tools.llamacpp_backend.factory.update_settings', return_value={}) as update:
            self.engine.salvar_configuracao_modelo({'model': 'C:/m/chat.gguf', 'load': True})
        self.assertEqual(update.call_args.args[0], {'model': 'C:/m/chat.gguf', 'load': True})

    def test_stop_closes_shared_resources(self):
        with patch('tools.mcp_client.close_all') as mcp, \
                patch('tools.inference_backend.shutdown') as shutdown, \
                patch('tools.action_log.close_session') as close:
            self.engine._stop()
        mcp.assert_called_once()
        shutdown.assert_called_once()
        close.assert_called_once()


import importlib.util

_HAS_WEBVIEW = importlib.util.find_spec('webview') is not None

@unittest.skipUnless(_HAS_WEBVIEW, 'pywebview not installed')
class DesktopApiTests(unittest.TestCase):
    def test_api_is_an_engine_and_mobile_listens_without_progress(self):
        from App.engine import VernaEngine
        from App.verna_ui_bridge import Api
        self.assertTrue(issubclass(Api, VernaEngine))
        api = Api.__new__(Api)
        VernaEngine.__init__(api)
        self.addCleanup(api._voice.close)
        api._mobile_event = Mock()
        api._add_listener(api._mobile_listener)
        api._publish('tool', {'conversation_id': 1, 'name': 'x', 'done': False, 'detail': ''})
        api._publish('progress', {'conversation_id': 1, 'text': 'p'})
        api._mobile_event.assert_called_once_with('tool', {'conversation_id': 1, 'name': 'x', 'done': False, 'detail': ''})

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
