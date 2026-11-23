"""The real REPL on a real Session, HostClient and loopback LocalHost, with a Mock engine.

Never touches the user's databases, model or registration file.
"""
import io
import queue
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from prompt_toolkit.output.plain_text import PlainTextOutput
from rich.console import Console

from App.cli import repl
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


class ReplOnRealHostTests(unittest.TestCase):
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

    def run_repl(self, engine, text, feed):
        host = LocalHost(engine, 'desktop', self.registration)
        host.start()
        self.addCleanup(host.stop)
        client = HostClient(f'http://127.0.0.1:{host.port}', host.token)
        connection = Connection(client, 'desktop', None, str(self.folder))
        session = Session(connection, str(self.folder), Options())
        console = Console(file=io.StringIO(), width=120, color_system=None)
        out = {}

        def must_not_reconnect(folder):
            raise AssertionError('the session must not be lost')

        with create_pipe_input() as inp:
            inp.send_text(text)

            def main():
                try:
                    out['code'] = repl.run(session, Options(), input=inp, output=DummyOutput(), console=console,
                                           history=InMemoryHistory(), connect=must_not_reconnect)
                finally:
                    session.close()
                    connection.close()

            runner = threading.Thread(target=main, daemon=True)
            runner.start()
            feed(inp)
            runner.join(30)
        self.assertFalse(runner.is_alive(), 'REPL did not finish')
        return out.get('code'), console.file.getvalue()

    def test_repl_with_real_session_and_host(self):
        answers = queue.Queue()
        asking = threading.Event()

        def run(cid, text, attachments, deep, autonomous, *, ui_request_id, channel, **kw):
            delta(engine, cid, ui_request_id, f'Hello from the engine about {text}.\n')
            answers.put(channel.confirm('task-1', cid, 'file_ops', {'action': 'write', 'path': 'x.txt'}))
            delta(engine, cid, ui_request_id, 'All done.\n')
            return f'Hello from the engine about {text}.\nAll done.'

        engine = make_engine(run)
        real_confirm = repl.approvals.ask_confirm
        rendered = io.StringIO()

        def confirm(event, **kw):
            asking.set()  # The live prompt has closed; the next keys reach this approval prompt.
            return real_confirm(event, **{**kw, 'output': PlainTextOutput(rendered)})

        def feed(inp):
            self.assertTrue(asking.wait(10), 'no approval prompt')
            time.sleep(0.2)
            inp.send_text('y')
            self.assertIs(answers.get(timeout=10), True)
            time.sleep(0.3)
            inp.send_text('/exit\r')

        with patch.object(repl.approvals, 'ask_confirm', confirm):
            code, out = self.run_repl(engine, 'the tests\r', feed)
        self.assertEqual(code, 0)
        self.assertIn('Hello from the engine about the tests.', out)
        self.assertIn('All done.', out)
        self.assertNotIn('Interrupted', out)
        self.assertNotIn('Reconnecting', out)
        # The approval shows what the host asked about, not a bare 'tool'.
        self.assertIn('Verna wants to run: file_ops (write) -> x.txt', rendered.getvalue())
        call = engine._run_desktop_task.call_args
        self.assertEqual(call.args[1], 'the tests')
        self.assertEqual(call.kwargs['working_folder'].casefold(), str(self.folder).casefold())
        self.assertEqual(call.kwargs['permission_level'], permissions.ASK)

    def test_menu_round_trip_through_host(self):
        answers = queue.Queue()
        asking = threading.Event()

        def run(cid, text, attachments, deep, autonomous, *, ui_request_id, channel, **kw):
            answers.put(channel.interact('task-1', cid, {'question': 'Which colour?', 'options': ['red', 'green'],
                                                         'allow_custom': False}))
            delta(engine, cid, ui_request_id, 'Picked.\n')
            return 'Picked.'

        engine = make_engine(run)
        real_menu = repl.approvals.ask_menu
        rendered = io.StringIO()

        def menu(event, **kw):
            asking.set()
            return real_menu(event, **{**kw, 'output': PlainTextOutput(rendered)})

        def feed(inp):
            self.assertTrue(asking.wait(10), 'no menu prompt')
            time.sleep(0.2)
            inp.send_text('\x1b[B\r')  # Down, Enter: the second option.
            self.assertEqual(answers.get(timeout=10), {'cancelled': False, 'answer': 'green', 'timed_out': False})
            time.sleep(0.3)
            inp.send_text('/exit\r')

        with patch.object(repl.approvals, 'ask_menu', menu):
            code, out = self.run_repl(engine, 'pick one\r', feed)
        self.assertEqual(code, 0)
        self.assertIn('Which colour?', rendered.getvalue())
        self.assertIn('Picked.', out)

    def test_escape_during_turn_cancels_on_host_once_through_session(self):
        started = threading.Event()
        cancelled = threading.Event()

        def run(cid, text, attachments, deep, autonomous, *, ui_request_id, channel, **kw):
            delta(engine, cid, ui_request_id, 'Working on it.\n')
            started.set()
            cancelled.wait(10)
            return 'Tarefa cancelada.'

        engine = make_engine(run)
        engine.cancelar_modo_autonomo.side_effect = lambda cid: cancelled.set() or True

        def feed(inp):
            self.assertTrue(started.wait(10), 'the turn did not start')
            time.sleep(0.4)
            inp.send_text('\x1b')
            self.assertTrue(cancelled.wait(10), 'the host was not asked to cancel')
            time.sleep(0.5)
            inp.send_text('/exit\r')

        with patch.object(Session, 'cancel', autospec=True, side_effect=Session.cancel) as session_cancel:
            code, out = self.run_repl(engine, 'go\r', feed)
        self.assertEqual(code, 0)
        self.assertEqual(session_cancel.call_count, 1)
        self.assertEqual(engine.cancelar_modo_autonomo.call_count, 1)
        self.assertIn('Working on it.', out)
        self.assertIn('Interrupted.', out)

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
