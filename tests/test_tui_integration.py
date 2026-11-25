"""The full-screen app on a real Session, HostClient and loopback LocalHost, with a Mock engine.

Never touches the user's databases, settings, model or registration file.
"""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from App.cli.args import Options
from App.cli.bootstrap import Connection
from App.cli.client import HostClient
from App.cli.session import Session
from App.local_host import LocalHost
from tests.test_cli_integration import delta, make_engine
from tools import conversation_store as chats, permissions, workspace_store as store


class TuiOnRealHostTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        for p in (patch.object(chats, 'DB_PATH', str(root / 'chats.db')),
                  patch.object(store, 'DB_PATH', root / 'workspace.db'),
                  patch.object(permissions, 'get_level', return_value=permissions.ASK),
                  patch('App.tui.app.settings_path', return_value=root / 'cli-tui.json')):
            p.start()
            self.addCleanup(p.stop)
        self.folder = root / 'proj'
        self.folder.mkdir()
        self.registration = root / 'cli-host.json'

    def make_app(self, engine):
        from App.tui.app import VernaApp
        host = LocalHost(engine, 'desktop', self.registration)
        host.start()
        self.addCleanup(host.stop)
        client = HostClient(f'http://127.0.0.1:{host.port}', host.token)
        connection = Connection(client, 'desktop', None, str(self.folder))
        session = Session(connection, str(self.folder), Options())
        self.addCleanup(connection.close)
        self.addCleanup(session.close)
        return VernaApp(session, Options())

    async def wait_for(self, pilot, condition, timeout=15.0):
        deadline = time.monotonic() + timeout
        while not condition():
            if time.monotonic() > deadline:
                self.fail('timed out waiting for the app')
            await pilot.pause(0.05)
        await pilot.pause()

    async def test_tui_with_real_session_and_host(self):
        answers = []
        finished = threading.Event()

        def run(cid, text, attachments, deep, autonomous, *, ui_request_id, channel, **kw):
            delta(engine, cid, ui_request_id, f'Hello from the engine about {text}.\n')
            answers.append(channel.confirm('task-1', cid, 'file_ops', {'action': 'write', 'path': 'x.txt'}))
            delta(engine, cid, ui_request_id, 'All done.\n')
            finished.set()
            return f'Hello from the engine about {text}.\nAll done.'

        engine = make_engine(run)
        app = self.make_app(engine)
        async with app.run_test(size=(110, 32)) as pilot:
            await pilot.pause()
            await pilot.press(*'the tests')
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: app._request is not None)
            await pilot.press('y')
            await self.wait_for(pilot, lambda: app.turns_finished >= 1 and finished.is_set())
            self.assertEqual(answers, [True])
            from App.tui.widgets import AnswerBlock
            text = ' '.join(b.text for b in app.screen.query(AnswerBlock))
            self.assertIn('Hello from the engine about the tests.', text)
            self.assertIn('All done.', text)
        call = engine._run_desktop_task.call_args
        self.assertEqual(call.args[1], 'the tests')
        self.assertEqual(call.kwargs['working_folder'].casefold(), str(self.folder).casefold())
        self.assertEqual(call.kwargs['permission_level'], permissions.ASK)

    async def test_plan_mode_turn_runs_read_only(self):
        def run(cid, text, attachments, deep, autonomous, *, ui_request_id, channel, **kw):
            delta(engine, cid, ui_request_id, 'A plan.\n')
            return 'A plan.'

        engine = make_engine(run)
        app = self.make_app(engine)
        session_level = app.session.permission
        async with app.run_test(size=(110, 32)) as pilot:
            await pilot.pause()
            await pilot.press('tab', 'tab')  # chat -> auto -> plan
            self.assertEqual(app.mode, 'plan')
            await pilot.press(*'plan it')
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: app.turns_finished >= 1)
        call = engine._run_desktop_task.call_args
        self.assertEqual(call.args[1], 'plan it')
        self.assertEqual(call.kwargs['permission_level'], 'read_only')
        self.assertFalse(call.args[4])  # Not autonomous.
        self.assertEqual(app.session.permission, session_level)  # Only that turn was read-only.

    async def test_tui_esc_cancels_through_session(self):
        started = threading.Event()
        cancelled = threading.Event()

        def run(cid, text, attachments, deep, autonomous, *, ui_request_id, channel, **kw):
            delta(engine, cid, ui_request_id, 'Working on it.\n')
            started.set()
            cancelled.wait(10)
            return 'Tarefa cancelada.'

        engine = make_engine(run)
        engine.cancelar_modo_autonomo.side_effect = lambda cid, request_id=None: cancelled.set() or True
        app = self.make_app(engine)
        with patch.object(Session, 'cancel', autospec=True, side_effect=Session.cancel) as session_cancel:
            async with app.run_test(size=(110, 32)) as pilot:
                await pilot.pause()
                await pilot.press('g', 'o')
                await pilot.press('enter')
                await self.wait_for(pilot, started.is_set)
                await pilot.pause(0.3)
                await pilot.press('escape')
                await self.wait_for(pilot, cancelled.is_set)
                await self.wait_for(pilot, lambda: app.turns_finished >= 1)
        self.assertEqual(session_cancel.call_count, 1)
        self.assertEqual(engine.cancelar_modo_autonomo.call_count, 1)


from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
