"""Background commands as services: readiness, pushed error deltas, and the TUI services panel."""
import json
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from App.cli import args as cli_args
from tests.test_tui_chat import ScriptSession, tool
from tests.test_tui_home import temp_settings, text_of
from tools import action_log, process_session, run_command, services, tool_result
from tools import execution_control as execution


def free_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


def wait_for_output(identity, text, stream='stdout', timeout=10):
    """Wait until a session's raw output contains ``text`` (without moving any cursor)."""
    session = process_session._sessions[identity]
    deadline = time.monotonic() + timeout
    while True:
        with session.lock:
            if text in ''.join(getattr(session, stream).parts):
                return
        if time.monotonic() > deadline:
            raise AssertionError(f'{text!r} never appeared in {stream}')
        time.sleep(.02)


class ScopedCommands(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.control = execution.ExecutionControl(timeout=60)
        scope = execution.scope(self.control)
        scope.__enter__()
        self.addCleanup(scope.__exit__, None, None, None)
        self.addCleanup(self.control.closed.set)  # The turn ends, as runtime_harness.run_turn does.
        self.addCleanup(process_session.close_sessions, self.control)

    def command(self, code, **args):
        return json.loads(run_command.run({'argv': [sys.executable, '-u', '-c', code],
                                           'cwd': str(self.root), **args}))


class Readiness(ScopedCommands):
    def test_port_readiness_returns_once_the_port_accepts_connections(self):
        port = free_port()
        code = ("import socket, time\n"
                "time.sleep(.5)\n"
                f"s = socket.socket(); s.bind(('127.0.0.1', {port})); s.listen()\n"
                "print('listening', flush=True)\n"
                "time.sleep(60)\n")
        started = time.monotonic()
        report = self.command(code, ready=f'port:{port}')
        self.assertTrue(report['ready'], report)
        self.assertTrue(report['running'])
        self.assertIsInstance(report['session_id'], str)
        self.assertLess(time.monotonic() - started, 15)
        with socket.create_connection(('127.0.0.1', port), timeout=2):
            pass

    def test_log_readiness_returns_when_output_matches(self):
        code = ("import time\n"
                "print('starting', flush=True)\n"
                "time.sleep(.5)\n"
                "print('Server ready at http://localhost:5173', flush=True)\n"
                "time.sleep(60)\n")
        started = time.monotonic()
        report = self.command(code, ready=r'log:ready at http://\S+')
        self.assertTrue(report['ready'], report)
        self.assertTrue(report['running'])
        self.assertIn('ready at', report['stdout'])
        self.assertLess(time.monotonic() - started, 15)

    def test_readiness_timeout_reports_not_ready_and_keeps_running(self):
        with patch.object(run_command, 'FOREGROUND_SECONDS', 1):
            started = time.monotonic()
            report = self.command('import time; time.sleep(60)', ready='log:never printed')
        self.assertFalse(report['ready'])
        self.assertTrue(report['running'])
        self.assertIn('not ready', report['ready_reason'])
        self.assertLess(time.monotonic() - started, 10)

    def test_a_command_that_exits_first_is_not_ready(self):
        report = self.command('import sys; print("boom"); sys.exit(3)', ready=f'port:{free_port()}')
        self.assertFalse(report['ready'])
        self.assertFalse(report['running'])
        self.assertEqual(report['exit_code'], 3)
        self.assertIn('exited', report['ready_reason'])

    def test_invalid_ready_values_are_refused_before_anything_runs(self):
        for bad in ('port:0', 'port:65536', 'port:abc', 'port:', 'port: 80', 'port:080', 'log:', 'log:(',
                    'tcp:80', '', 5, True, ['port:80']):
            with self.subTest(ready=bad), self.assertRaises(ValueError):
                self.command('print(1)', ready=bad)
        self.assertEqual(process_session.active_sessions(self.control), [])
        self.assertEqual(process_session.pending_outcomes(self.control), [])

    def test_the_schema_offers_ready_in_one_short_sentence(self):
        prop = run_command.SCHEMA['function']['parameters']['properties']['ready']
        self.assertEqual(prop['type'], 'string')
        self.assertLessEqual(len(prop['description']), 140)
        self.assertEqual(prop['description'].count('. '), 0)


class PushedDeltas(ScopedCommands):
    def test_only_new_error_and_warning_lines_are_reported(self):
        code = ("import sys, time\n"
                "print('READY', flush=True)\n"
                "time.sleep(.6)\n"
                "print('GET / 200')\n"
                "print('ERROR in src/App.tsx: Unexpected token')\n"
                "print('compiled')\n"
                "print('Warning: deprecated option', file=sys.stderr, flush=True)\n"
                "print('MARK', flush=True)\n"
                "time.sleep(60)\n")
        report = self.command(code, ready='log:READY')
        identity = report['session_id']
        self.assertEqual(services.delta(self.control), [])  # READY was already shown
        wait_for_output(identity, 'MARK')
        wait_for_output(identity, 'deprecated', 'stderr')
        news = services.delta(self.control)
        self.assertEqual(len(news), 1, news)
        item = news[0]
        self.assertEqual(item['session_id'], identity)
        self.assertTrue(item['running'])
        self.assertNotIn('exit_code', item)
        self.assertEqual(item['lines'], ['ERROR in src/App.tsx: Unexpected token', 'Warning: deprecated option'])
        self.assertIn('3 other new lines', item['omitted'])
        self.assertIn(sys.executable[:20], item['command'])
        self.assertLessEqual(len(item['command']), 80)
        self.assertEqual(services.delta(self.control), [])  # nothing new since

    def test_lines_are_capped_per_session(self):
        code = ("import time\n"
                "print('READY', flush=True)\n"
                "time.sleep(.6)\n"
                "for i in range(30):\n"
                "    print(('error %02d ' % i).ljust(120, 'x'))\n"
                "print('MARK', flush=True)\n"
                "time.sleep(60)\n")
        identity = self.command(code, ready='log:READY')['session_id']
        wait_for_output(identity, 'MARK')
        item = services.delta(self.control)[0]
        self.assertLessEqual(len(item['lines']), 8)
        self.assertLessEqual(sum(map(len, item['lines'])), 800)
        self.assertIn(f"{30 - len(item['lines']) + 1} other new lines", item['omitted'])

    def test_an_ended_session_reports_its_exit_once(self):
        code = ("import sys, time\n"
                "print('READY', flush=True)\n"
                "time.sleep(.6)\n"
                "print('Traceback (most recent call last):', file=sys.stderr)\n"
                "print('  File \"app.py\", line 1', file=sys.stderr)\n"
                "print('ValueError: bad', file=sys.stderr)\n"
                "sys.exit(1)\n")
        identity = self.command(code, ready='log:READY')['session_id']
        self.assertTrue(process_session._sessions[identity].finished.wait(10))
        item = services.delta(self.control)[0]
        self.assertFalse(item['running'])
        self.assertEqual(item['exit_code'], 1)
        self.assertEqual(item['lines'], ['Traceback (most recent call last):', 'ValueError: bad'])
        self.assertEqual(services.delta(self.control), [])

    def test_output_already_polled_is_not_repeated(self):
        code = ("import time\n"
                "print('READY', flush=True)\n"
                "time.sleep(.6)\n"
                "print('error: once', flush=True)\n"
                "time.sleep(60)\n")
        identity = self.command(code, ready='log:READY')['session_id']
        wait_for_output(identity, 'error: once')
        polled = tool_result.payload(process_session.run({'session_id': identity, 'action': 'poll',
                                                          'yield_time_ms': 0}))
        self.assertIn('error: once', polled['stdout'])
        self.assertEqual(services.delta(self.control), [])

    def test_attach_leaves_the_result_untouched_when_nothing_is_new(self):
        result = tool_result.dumps({'text': 'hello'})
        self.assertIs(services.attach(result, self.control), result)
        self.command('import time; time.sleep(60)', yield_time_ms=100)
        self.assertIs(services.attach(result, self.control), result)

    def test_attach_wraps_text_data(self):
        code = ("import time\n"
                "print('READY', flush=True)\n"
                "time.sleep(.6)\n"
                "print('panic: oh no', flush=True)\n"
                "time.sleep(60)\n")
        identity = self.command(code, ready='log:READY')['session_id']
        wait_for_output(identity, 'panic')
        merged = tool_result.normalize(services.attach(tool_result.dumps('plain text'), self.control))
        self.assertTrue(merged['ok'])
        self.assertEqual(merged['data']['output'], 'plain text')
        self.assertEqual(merged['data']['services'][0]['lines'], ['panic: oh no'])


class EndedTurnsDoNotBlockNewCommands(unittest.TestCase):
    def test_unread_sessions_of_an_ended_turn_make_room_for_new_commands(self):
        ended, fresh = execution.ExecutionControl(timeout=60), execution.ExecutionControl(timeout=60)
        self.addCleanup(process_session.close_sessions, fresh)
        with patch.object(process_session, '_sessions', {}), patch.object(process_session, 'MAX_SESSIONS', 1), \
                tempfile.TemporaryDirectory() as cwd:
            with execution.scope(ended):
                for _ in range(2):  # Background commands the turn never polled to the end.
                    report = json.loads(run_command.run({'argv': [sys.executable, '-c', 'import time; time.sleep(.3)'],
                                                         'cwd': cwd, 'yield_time_ms': 0}))
                    self.assertTrue(report['running'])
                    self.assertTrue(process_session._sessions[report['session_id']].finished.wait(10))
            ended.closed.set()
            with execution.scope(fresh):
                report = json.loads(run_command.run({'argv': [sys.executable, '-c', 'print(1)'], 'cwd': cwd}))
        self.assertEqual(report['exit_code'], 0)


class DeltasInTheConversation(unittest.TestCase):
    def test_the_next_file_ops_result_carries_only_the_new_error_lines(self):
        from App.verna_core import VernaCore
        code = ("import sys, time\n"
                "print('READY', flush=True)\n"
                "time.sleep(.6)\n"
                "print('GET /app.js 200')\n"
                "print('error TS2304: Cannot find name foo', flush=True)\n"
                "print('MARK', flush=True)\n"
                "time.sleep(60)\n")
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as audit, \
                patch.object(action_log, 'DB_PATH', Path(audit) / 'a.sqlite3'):
            (Path(folder) / 'app.py').write_text("print('hi')\n")
            core = VernaCore(None, persistir=False, confirm=lambda n, a: True)
            core._project_folder = folder
            results = []

            def turn(self):
                self._executar_chamadas([('run_command', {'argv': [sys.executable, '-u', '-c', code],
                                                          'ready': 'log:READY'})])
                results.append(tool_result.normalize(self.historico[-1]['content']))
                wait_for_output(results[0]['data']['session_id'], 'MARK')
                self._executar_chamadas([('file_ops', {'action': 'read', 'path': 'app.py'})])
                results.append(tool_result.normalize(self.historico[-1]['content']))
                self._executar_chamadas([('file_ops', {'action': 'list', 'path': '.'})])
                results.append(tool_result.normalize(self.historico[-1]['content']))

            core._runtime_harness.run_turn(core, turn)
        started, read, listed = results
        self.assertTrue(started['ok'], started['error'])
        self.assertTrue(started['data']['ready'])
        self.assertNotIn('services', started['data'])
        self.assertTrue(read['ok'], read['error'])
        self.assertIn("print('hi')", json.dumps(read['data']))
        news = read['data']['services']
        self.assertEqual(len(news), 1)
        self.assertEqual(news[0]['session_id'], started['data']['session_id'])
        self.assertEqual(news[0]['lines'], ['error TS2304: Cannot find name foo'])
        self.assertTrue(listed['ok'], listed['error'])
        self.assertNotIn('services', listed['data'])


def envelope(data):
    return {'result_version': 1, 'ok': True, 'status': 'ok', 'data': data, 'error': None}


SID = 'a' * 32


class ServicesTracker(unittest.TestCase):
    def tracker(self):
        from App.tui.glance import Services
        self.now = 100.0
        return Services(clock=lambda: self.now)

    def test_a_running_command_is_listed_until_a_poll_says_it_ended(self):
        services = self.tracker()
        services.observe('run_command', '$ npm run dev', json.dumps(envelope(
            {'session_id': SID, 'running': True, 'stdout': 'ready', 'stderr': 'Warning: old node',
             'elapsed_seconds': 4})))
        self.now = 110.0
        self.assertEqual(services.lines(), ['npm run dev · 14s', '! Warning: old node'])
        services.observe('process_session', 'poll', json.dumps(envelope({'session_id': SID, 'running': False})))
        self.assertEqual(services.lines(), [])

    def test_service_news_updates_the_last_error_and_removes_ended_sessions(self):
        services = self.tracker()
        services.observe('run_command', '$ npm run dev', json.dumps(envelope({'session_id': SID, 'running': True})))
        news = {'session_id': SID, 'command': 'npm run dev', 'running': True, 'lines': ['error one', 'error two']}
        services.observe('file_ops', 'read a.py', json.dumps(envelope({'text': 'x', 'services': [news]})))
        self.assertEqual(services.lines()[1], '! error two')
        ended = {'session_id': SID, 'command': 'npm run dev', 'running': False, 'exit_code': 1}
        services.observe('file_ops', 'read a.py', json.dumps(envelope({'output': 'x', 'services': [ended]})))
        self.assertEqual(services.lines(), [])

    def test_a_finished_command_and_a_cut_short_result(self):
        services = self.tracker()
        services.observe('run_command', '$ pytest', json.dumps(envelope({'session_id': SID, 'running': False,
                                                                         'exit_code': 0})))
        self.assertEqual(services.lines(), [])
        cut = json.dumps(envelope({'session_id': SID, 'running': True, 'stdout': 'x' * 20000}))[:12000]
        services.observe('run_command', '$ npm start', cut)
        self.assertEqual(services.lines(), ['npm start · 0s'])


class ServicesPanel(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp_settings(self)

    def app(self, session):
        from App.tui.app import VernaApp
        return VernaApp(session, cli_args.Options())

    async def wait_for(self, pilot, condition, timeout=5.0):
        deadline = time.monotonic() + timeout
        while not condition():
            if time.monotonic() > deadline:
                self.fail('timed out waiting for the app')
            await pilot.pause(0.02)
        await pilot.pause()

    def started(self):
        return [tool('run_command', {'command': 'npm run dev', 'ready': 'port:5173'}),
                tool('run_command', envelope({'session_id': SID, 'running': True, 'ready': True,
                                              'stdout': 'VITE ready', 'stderr': '', 'elapsed_seconds': 2.0}),
                     done=True, status='ok')]

    async def test_the_services_section_appears_while_a_service_runs_and_leaves_with_the_turn(self):
        news = {'session_id': SID, 'command': 'npm run dev', 'running': True,
                'lines': ['ERROR: Failed to resolve import "./Foo"']}
        session = ScriptSession(self.started() + [
            tool('file_ops', {'action': 'read', 'path': 'a.py'}),
            tool('file_ops', envelope({'text': 'x', 'services': [news]}), done=True, status='ok')], block=True)
        app = self.app(session)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            await pilot.press(*'start it')
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: app.chat is not None and app.chat.is_mounted)
            panel = app.chat.query_one('#glance-running')
            await self.wait_for(pilot, lambda: 'Failed to resolve' in text_of(panel))
            self.assertIn('npm run dev', text_of(panel))
            self.assertIn('RUNNING', text_of(panel))
            done = app.turns_finished
            session.release.set()
            await self.wait_for(pilot, lambda: app.turns_finished > done)
            await self.wait_for(pilot, lambda: 'nothing now' in text_of(panel))

    async def test_a_service_that_ended_leaves_the_panel(self):
        from App.tui.widgets import ToolLine
        session = ScriptSession(self.started() + [
            tool('process_session', {'action': 'terminate', 'session_id': SID}),
            tool('process_session', envelope({'session_id': SID, 'running': False, 'terminated': True,
                                              'stdout': '', 'stderr': ''}), done=True, status='ok'),
            tool('file_ops', {'action': 'read', 'path': 'a.py'}),
            tool('file_ops', envelope({'text': 'x'}), done=True, status='ok')], block=True)
        app = self.app(session)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            await pilot.press(*'go')
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: app.chat is not None and app.chat.is_mounted)
            await self.wait_for(pilot, lambda: len(app.chat.transcript.query(ToolLine)) >= 3)
            panel = app.chat.query_one('#glance-running')
            self.assertIn('nothing now', text_of(panel))
            self.assertEqual(app.chat.services.lines(), [])
            session.release.set()

    async def test_the_section_is_hidden_with_no_services(self):
        session = ScriptSession([tool('file_ops', {'action': 'read', 'path': 'a.py'}),
                                 tool('file_ops', envelope({'text': 'x'}), done=True, status='ok')])
        app = self.app(session)
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            done = app.turns_finished
            await pilot.press(*'hi')
            await pilot.press('enter')
            await self.wait_for(pilot, lambda: app.turns_finished > done)
            self.assertIn('nothing now', text_of(app.chat.query_one('#glance-running')))


from tests.inference_isolation import isolate_module  # noqa: E402
isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
