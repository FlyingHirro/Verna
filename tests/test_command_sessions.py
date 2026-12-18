"""Real subprocess coverage for the coding-agent command/session contract."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from tools import execution_control as execution
from tools import process_session, run_command, execute_code, tool_result, run_tests
from tools import operation_guard


class CommandSessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.control = execution.ExecutionControl(timeout=30)
        self.scope = execution.scope(self.control)
        self.scope.__enter__()
        self.addCleanup(self.scope.__exit__, None, None, None)
        self.addCleanup(process_session.close_sessions, self.control)

    def command(self, code, **args):
        return json.loads(run_command.run({'argv': [sys.executable, '-u', '-c', code],
                                           'cwd': str(self.root), **args}))

    def poll(self, identity, **args):
        return tool_result.payload(process_session.run({'session_id': identity, 'action': 'poll', **args}))

    def test_arbitrary_argv_receives_cwd_environment_and_full_output(self):
        value = self.command("import os;print(os.getcwd());print(os.environ['VERNA_COMMAND_TEST']);print('x'*3000)",
                             env={'VERNA_COMMAND_TEST': 'present'})
        self.assertFalse(value['running'])
        self.assertEqual(value['exit_code'], 0)
        self.assertIn(str(self.root), value['stdout'])
        self.assertIn('present', value['stdout'])
        self.assertIn('x' * 3000, value['stdout'])
        self.assertFalse(value['truncated'])

    def test_arbitrary_native_shell_command(self):
        command = "[Console]::Write('native-shell')" if os.name == 'nt' else "printf native-shell"
        value = json.loads(run_command.run({'command': command, 'cwd': str(self.root)}))
        self.assertEqual(value['stdout'], 'native-shell', value)
        self.assertEqual(value['exit_code'], 0)

    def test_nonzero_exit_is_retained_and_classified_as_failure(self):
        value = self.command("import sys;print('failed',file=sys.stderr);sys.exit(7)")
        self.assertEqual(value['exit_code'], 7)
        self.assertIn('failed', value['stderr'])
        self.assertEqual(tool_result.normalize(value)['status'], 'error')

    def test_session_stdin_and_poll_do_not_restart_command(self):
        value = self.command("print('ready',flush=True);line=input();print('reply:'+line)", yield_time_ms=50)
        self.assertTrue(value['running'], value)
        identity = value['session_id']
        self.assertIn(identity, process_session.active_sessions())
        written = tool_result.payload(process_session.run({'session_id': identity,
            'action': 'write', 'stdin': 'hello\n', 'close_stdin': True, 'yield_time_ms': 1000}))
        self.assertFalse(written['running'], written)
        self.assertEqual(written['exit_code'], 0)
        self.assertIn('reply:hello', value['stdout'] + written['stdout'])
        self.assertNotIn(identity, process_session.active_sessions())

    def test_output_pages_and_offsets_recover_complete_unicode_output(self):
        text = 'a\u00e7\U0001f680' * 1000
        value = self.command(f"import sys;sys.stdout.write({text!r})", max_output_chars=256)
        self.assertTrue(value['truncated'], value)
        joined = value['stdout']
        identity = value['session_id']
        while value['stdout_page']['truncated']:
            value = self.poll(identity, yield_time_ms=0, max_output_chars=256)
            joined += value['stdout']
        self.assertEqual(joined, text)
        replay = self.poll(identity, stdout_offset=0, yield_time_ms=0, max_output_chars=256)
        self.assertEqual(replay['stdout'], text[:256])

    def test_output_retention_reports_exact_loss_instead_of_silent_truncation(self):
        with patch.object(process_session, 'MAX_RETAINED_CHARS', 128):
            value = self.command("import sys;sys.stdout.write('x'*10000+'TAIL')", max_output_chars=256)
        self.assertTrue(value['output_lost'], value)
        self.assertEqual(value['stdout_page']['dropped_chars'], 10004 - 128)
        self.assertTrue(value['stdout'].endswith('TAIL'))

    def test_a_session_of_another_conversation_is_inaccessible(self):
        # B75's one rule: sessions are reachable from any turn of the SAME conversation,
        # never from another conversation's, and poll/terminate agree on both.
        self.control.info = {'conversation_id': 'chat-a'}
        value = self.command("import time;time.sleep(30)", yield_time_ms=0)
        other = execution.ExecutionControl()
        other.info = {'conversation_id': 'chat-b'}
        with execution.scope(other):
            for action in ('poll', 'terminate'):
                with self.subTest(action=action), self.assertRaisesRegex(ValueError, 'another conversation'):
                    process_session.run({'session_id': value['session_id'], 'action': action, 'yield_time_ms': 0})
        self.assertIn(value['session_id'], process_session.active_sessions())

    def test_a_later_turn_can_poll_and_terminate_a_session_from_an_ended_turn(self):
        # B75: a watch started in one turn can be picked up by the next; poll and
        # terminate behave identically for it.
        earlier = execution.ExecutionControl()
        with execution.scope(earlier):
            value = self.command("import time;time.sleep(30)", yield_time_ms=0)
        earlier.closed.set()  # the turn ended normally
        with execution.scope(execution.ExecutionControl()):
            alive = self.poll(value['session_id'], yield_time_ms=0)
            self.assertTrue(alive['running'], alive)
            stopped = tool_result.normalize(process_session.run(
                {'session_id': value['session_id'], 'action': 'terminate', 'yield_time_ms': 0}))
        self.assertTrue(stopped['ok'], stopped)
        self.assertTrue(stopped['data']['terminated'])

    def test_poll_and_terminate_say_the_same_thing_about_a_gone_session(self):
        messages = []
        with execution.scope(execution.ExecutionControl()):
            for action in ('poll', 'terminate'):
                with self.subTest(action=action), self.assertRaises(ValueError) as gone:
                    process_session.run({'session_id': 'f' * 32, 'action': action, 'yield_time_ms': 0})
                messages.append(str(gone.exception))
        self.assertEqual(len(set(messages)), 1, messages)
        self.assertIn('Run the command again', messages[0])

    def test_local_timeout_kills_process_and_is_explicit(self):
        value = self.command("import time;time.sleep(30)", timeout=1)
        self.assertFalse(value['running'])
        self.assertTrue(value['timed_out'], value)
        self.assertEqual(tool_result.normalize(value)['status'], 'timeout')

    def test_yielded_session_survives_without_polling_until_its_own_timeout(self):
        # A server the model drives through other tools must not die because
        # process_session went unpolled; the turn and timeout bound its life.
        with patch.object(process_session, 'RETENTION_SECONDS', .1):
            value = self.command("import time;time.sleep(30)", yield_time_ms=0)
            session = process_session._sessions[value['session_id']]
            self.assertFalse(session.finished.wait(.5))
            alive = self.poll(value['session_id'], yield_time_ms=0)
        self.assertTrue(alive['running'], alive)
        self.assertNotIn('error', alive)

    def test_explicit_termination_is_successful_action_with_actual_exit_code(self):
        value = self.command("import time;time.sleep(30)", yield_time_ms=0)
        stopped = tool_result.normalize(process_session.run({'session_id': value['session_id'],
            'action': 'terminate', 'yield_time_ms': 0}))
        self.assertTrue(stopped['ok'], stopped)
        self.assertTrue(stopped['data']['terminated'])
        self.assertFalse(stopped['data']['running'])
        self.assertIsNotNone(stopped['data']['exit_code'])

    def test_parent_cancellation_stops_synchronous_wait(self):
        timer = threading.Timer(.15, self.control.event.set)
        timer.start()
        self.addCleanup(timer.join)
        before = time.monotonic()
        with self.assertRaises(execution.OperationStopped):
            self.command("import time;time.sleep(30)")
        self.assertLess(time.monotonic() - before, 3)
        self.assertEqual(process_session.active_sessions(self.control), [])

    def test_turn_closure_keeps_a_running_session_and_cancellation_reaps_it(self):
        # B75: a normally ended turn no longer kills the command; cancellation and
        # deadlines still do, promptly.
        value = self.command("import time;time.sleep(30)", yield_time_ms=20)
        self.control.closed.set()
        session = process_session._sessions[value['session_id']]
        self.assertFalse(session.finished.wait(.3))
        self.control.event.set()
        self.assertTrue(session.finished.wait(3))
        self.assertEqual(session.status, 'cancelled')
        self.assertIsNotNone(session.exit_code)

    def test_async_python_keeps_script_until_finish_and_imports_project(self):
        (self.root / 'project_value.py').write_text('VALUE=42', encoding='utf-8')
        value = json.loads(execute_code.run({'language': 'python', 'cwd': str(self.root),
            'code': 'import project_value,time;time.sleep(.1);print(project_value.VALUE)', 'yield_time_ms': 0}))
        finished = self.poll(value['session_id'], yield_time_ms=1000)
        self.assertEqual(finished['exit_code'], 0, finished)
        self.assertEqual(finished['stdout'].strip(), '42')
        session = process_session._sessions[value['session_id']]
        self.assertFalse(Path(session.argv[-1]).exists())

    def test_preset_and_package_validation_remain_compatible(self):
        with patch.dict(run_command.COMMANDS, {'fixture': [sys.executable, '-c', "print('preset')"]}):
            value = json.loads(run_command.run({'command': 'fixture'}))
        self.assertEqual(value['stdout'].strip(), 'preset')
        value = run_command.run({'command': 'pip_install', 'packages': '--target nope'})
        self.assertTrue(value.startswith('Error:'), value)

    def test_terminal_outcomes_must_be_read_and_keep_origin(self):
        value = self.command("import time;time.sleep(.1);raise SystemExit(7)", yield_time_ms=0)
        identity = value['session_id']
        session = process_session._sessions[identity]
        self.assertTrue(session.finished.wait(3))
        self.assertIn(identity, process_session.pending_outcomes())
        self.assertEqual(process_session.origin(identity)['tool'], 'run_command')
        outcome = tool_result.normalize(process_session.run({'session_id': identity,
            'action': 'poll', 'yield_time_ms': 0}))
        self.assertFalse(outcome['ok'])
        self.assertNotIn(identity, process_session.pending_outcomes())

    def test_a_yielded_undeclared_command_leaves_files_usable_and_stays_controllable(self):
        # The review found a backgrounded dev server blocked every read and edit; an
        # undeclared command gives up its implicit whole-filesystem lease once it yields.
        with operation_guard.guard('run_command', {'cwd': str(self.root)}, {}):
            value = self.command("import time;time.sleep(30)", yield_time_ms=0)
        for name, args in [('file_ops', {'action': 'read', 'path': str(self.root / 'x')}),
                           ('file_ops', {'action': 'write', 'path': str(self.root / 'x')})]:
            with self.subTest(name=name), operation_guard.guard(name, args, {}):
                pass
        with operation_guard.guard('process_session', {'action': 'terminate'}, {}):
            stopped = tool_result.normalize(process_session.run({'session_id': value['session_id'],
                'action': 'terminate', 'yield_time_ms': 0}))
        self.assertTrue(stopped['ok'], stopped)
        with operation_guard.guard('file_ops', {'action': 'read', 'path': str(self.root / 'x')}, {}):
            pass

    def test_expected_exit_codes_preserve_evidence_and_allow_no_match(self):
        value = tool_result.normalize(run_command.run({'argv': [sys.executable, '-c', 'raise SystemExit(1)'],
            'expected_exit_codes': [0, 1]}))
        self.assertTrue(value['ok'], value)
        self.assertEqual(value['data']['exit_code'], 1)
        unexpected = tool_result.normalize(run_command.run({'argv': [sys.executable, '-c', 'pass'],
            'expected_exit_codes': [1]}))
        self.assertFalse(unexpected['ok'], unexpected)
        self.assertEqual(unexpected['data']['exit_code'], 0)

    def test_unread_finished_sessions_cannot_exceed_retention_capacity(self):
        with patch.dict(process_session._sessions, {}, clear=True), patch.object(process_session, 'MAX_SESSIONS', 2):
            identities = []
            for index in range(4):
                value = self.command(f"import time;time.sleep(.03);print({index})", yield_time_ms=0)
                identities.append(value['session_id'])
                self.assertTrue(process_session._sessions[value['session_id']].finished.wait(3))
            self.assertEqual(set(process_session.pending_outcomes()), set(identities))
            with self.assertRaisesRegex(ValueError, 'poll completed command sessions first'):
                self.command("print('must not run')")
            self.assertEqual(len(process_session._sessions), 4)
            self.poll(identities[0], yield_time_ms=0)
            self.command("print('capacity recovered')")
            self.assertEqual(len(process_session._sessions), 4)
            self.assertNotIn(identities[0], process_session._sessions)
            self.assertTrue(set(identities[1:]) <= set(process_session._sessions))

    def test_run_tests_still_receives_raw_default_success_and_failure_payloads(self):
        path = self.root / 'test_value.py'
        for expected, actual in ((True, True), (True, False)):
            path.write_text('import unittest\nclass Value(unittest.TestCase):\n'
                            f' def test_value(self): self.assertEqual({actual!r}, {expected!r})\n', encoding='utf-8')
            with operation_guard.guard('run_tests', {'project': str(self.root)}, {}):
                report = json.loads(run_tests.run({'project': str(self.root), 'start_dir': '.'}))
            self.assertEqual(report['tests_run'], 1, report)
            self.assertEqual(report['passed'], expected == actual, report)

    def test_invalid_arguments_fail_before_process_start(self):
        # command + argv naming the same command runs argv (2026-12-01); conflicting ones still fail here.
        for args in ({'command': 'y', 'argv': ['x']}, {'command': 'x --a', 'argv': ['x', '--b']}, {'argv': []}, {'command': 'x', 'timeout': float('nan')},
                     {'command': 'x', 'cwd': str(self.root / 'missing')}, {'command': 'x', 'env': {'X': 1}},
                     {'command': 'x', 'max_output_chars': 1}):
            with self.subTest(args=args), patch.object(process_session.CommandSession, '_run') as launch:
                with self.assertRaises(ValueError):
                    run_command.run(args)
                launch.assert_not_called()

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
