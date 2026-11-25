"""A real Session on a real HostClient and loopback LocalHost, with a Mock engine.

The full-screen app drives this Session (tests/test_tui_integration.py covers it end to end);
these tests check the Session callbacks it relies on: streamed text, approvals, menus, cancel.

Never touches the user's databases, model or registration file.
"""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from App.cli.approvals import confirm_header
from App.cli.args import Options
from App.cli.bootstrap import Connection
from App.cli.client import HostClient
from App.cli.session import Session
from App.local_host import LocalHost
from tools import conversation_store as chats, permissions, workspace_store as store


def make_engine(run):
    engine = Mock()
    engine._cores = {}
    listeners = []
    engine.publish = lambda kind, data: [fn(kind, data) for fn in list(listeners)]
    engine._add_listener.side_effect = lambda fn: listeners.append(fn) or (lambda: listeners.remove(fn))
    engine._run_desktop_task.side_effect = run
    engine.obter_opcoes_nivel_thinking.return_value = [{'value': 'low'}, {'value': 'high'}]
    engine.obter_nivel_thinking.return_value = 'low'
    engine.cancelar_modo_autonomo.return_value = True
    engine.listar_modelos.return_value = {'directory': 'C:/models', 'models': []}
    engine.listar_ferramentas.return_value = [{'name': 'file_ops', 'description': ''}]
    engine.listar_skills.return_value = []
    engine.skills_ativas.return_value = []
    return engine


def delta(engine, cid, request_id, text):
    engine.publish('text', {'conversation_id': cid, 'kind': 'delta', 'text': text, 'ui_request_id': request_id})


class SessionOnRealHostTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        for p in (patch.object(chats, 'DB_PATH', str(root / 'chats.db')),
                  patch.object(store, 'DB_PATH', root / 'workspace.db'),
                  patch.object(permissions, 'get_level', return_value=permissions.ASK)):
            p.start()
            self.addCleanup(p.stop)
        self.folder = root / 'proj'
        self.folder.mkdir()
        self.registration = root / 'cli-host.json'

    def session(self, engine):
        host = LocalHost(engine, 'desktop', self.registration)
        host.start()
        self.addCleanup(host.stop)
        client = HostClient(f'http://127.0.0.1:{host.port}', host.token)
        connection = Connection(client, 'desktop', None, str(self.folder))
        self.addCleanup(connection.close)
        session = Session(connection, str(self.folder), Options())
        self.addCleanup(session.close)
        return session

    def turn(self, session, text, *, on_confirm=None, on_menu=None):
        """Run one turn on a worker thread (as the app does); returns (result, streamed text)."""
        texts, out = [], {}

        def on_event(event):
            data = event.get('data') or {}
            if event.get('kind') == 'text' and data.get('kind') == 'delta':
                texts.append(data.get('text') or '')

        def unexpected(data):
            raise AssertionError(f'unexpected request {data}')

        worker = threading.Thread(target=lambda: out.__setitem__('result', session.run_turn(
            text, on_event=on_event, on_confirm=on_confirm or unexpected, on_menu=on_menu or unexpected)),
            daemon=True)
        worker.start()
        return worker, out, texts

    def finish(self, worker, out, texts):
        worker.join(30)
        self.assertFalse(worker.is_alive(), 'the turn did not finish')
        return out['result'], ''.join(texts)

    def test_turn_with_approval_on_real_session_and_host(self):
        answers, asked = [], []

        def run(cid, text, attachments, deep, autonomous, *, ui_request_id, channel, **kw):
            delta(engine, cid, ui_request_id, f'Hello from the engine about {text}.\n')
            answers.append(channel.confirm('task-1', cid, 'file_ops', {'action': 'write', 'path': 'x.txt'}))
            delta(engine, cid, ui_request_id, 'All done.\n')
            return f'Hello from the engine about {text}.\nAll done.'

        engine = make_engine(run)
        session = self.session(engine)
        result, text = self.finish(*self.turn(session, 'the tests',
                                              on_confirm=lambda data: asked.append(data) or 'yes'))
        self.assertEqual(result.status, 'completed')
        self.assertEqual(answers, [True])
        self.assertIn('Hello from the engine about the tests.', text)
        self.assertIn('All done.', text)
        # The approval shows what the host asked about, not a bare 'tool'.
        self.assertEqual(confirm_header(asked[0]), 'Verna wants to run: file_ops (write) -> x.txt')
        call = engine._run_desktop_task.call_args
        self.assertEqual(call.args[1], 'the tests')
        self.assertEqual(call.kwargs['working_folder'].casefold(), str(self.folder).casefold())
        self.assertEqual(call.kwargs['permission_level'], permissions.ASK)

    def test_menu_round_trip_through_host(self):
        answers, asked = [], []

        def run(cid, text, attachments, deep, autonomous, *, ui_request_id, channel, **kw):
            answers.append(channel.interact('task-1', cid, {'question': 'Which colour?', 'options': ['red', 'green'],
                                                            'allow_custom': False}))
            delta(engine, cid, ui_request_id, 'Picked.\n')
            return 'Picked.'

        engine = make_engine(run)
        session = self.session(engine)
        result, text = self.finish(*self.turn(session, 'pick one',
                                              on_menu=lambda data: asked.append(data) or 'green'))
        self.assertEqual(result.status, 'completed')
        self.assertEqual(asked[0]['question'], 'Which colour?')
        self.assertEqual(answers, [{'cancelled': False, 'answer': 'green', 'timed_out': False}])
        self.assertIn('Picked.', text)

    def test_cancel_during_turn_cancels_on_host_once(self):
        started = threading.Event()
        cancelled = threading.Event()

        def run(cid, text, attachments, deep, autonomous, *, ui_request_id, channel, **kw):
            delta(engine, cid, ui_request_id, 'Working on it.\n')
            started.set()
            cancelled.wait(10)
            return 'Tarefa cancelada.'

        engine = make_engine(run)
        engine.cancelar_modo_autonomo.side_effect = lambda cid, request_id=None: cancelled.set() or True
        session = self.session(engine)
        worker, out, texts = self.turn(session, 'go')
        self.assertTrue(started.wait(10), 'the turn did not start')
        time.sleep(0.3)
        self.assertTrue(session.cancel())
        self.assertTrue(cancelled.wait(10), 'the host was not asked to cancel')
        result, text = self.finish(worker, out, texts)
        self.assertEqual(engine.cancelar_modo_autonomo.call_count, 1)
        self.assertIn('Working on it.', text)
        self.assertNotEqual(result.status, 'completed')


from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
