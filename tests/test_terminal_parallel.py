"""Real native terminals and compatible concurrent resource leases."""
import contextvars
import gc
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from tools import execution_control as execution, operation_guard, process_session, run_command, tool_result


def plain(text):
    text = re.sub(r'\x1b\][^\x07]*(?:\x07|\x1b\\)', '', text)
    return re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', text)


class TerminalParallelTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.control = execution.ExecutionControl(timeout=30)
        self.scope = execution.scope(self.control)
        self.scope.__enter__()
        self.addCleanup(self.scope.__exit__, None, None, None)
        self.addCleanup(process_session.close_sessions, self.control)

    def run_command(self, code, **kwargs):
        args = {'argv': [sys.executable, '-u', '-c', code], 'cwd': str(self.root), **kwargs}
        with operation_guard.guard('run_command', args, {}) as verify:
            verify()
            return tool_result.payload(run_command.run(args))

    @unittest.skipUnless(os.name == 'nt', 'Windows ConPTY')
    def test_native_terminal_has_real_tty_and_merged_stderr(self):
        result = self.run_command("import sys;print('TTY',sys.stdin.isatty(),sys.stdout.isatty(),sys.stderr.isatty());print('ERROR-MARKER',file=sys.stderr)", tty=True)
        text = plain(result['stdout'])
        self.assertIn('TTY True True True', text)
        self.assertIn('ERROR-MARKER', text)
        self.assertEqual(result['stderr'], '')
        self.assertEqual(result['exit_code'], 0)
        self.assertEqual(result['output_format'], 'utf8-vt')

    @unittest.skipUnless(os.name == 'nt', 'Windows ConPTY')
    def test_terminal_input_resize_and_exit_status(self):
        result = self.run_command("import os;print('READY',flush=True);value=input();print('REPLY:'+value);print('SIZE',os.get_terminal_size().columns,os.get_terminal_size().lines);raise SystemExit(7)",
                                  tty=True, rows=25, cols=90, yield_time_ms=100)
        self.assertTrue(result['running'], result)
        identity = result['session_id']
        resized = tool_result.payload(process_session.run({'action': 'resize', 'session_id': identity,
                                                           'rows': 35, 'cols': 110, 'yield_time_ms': 0}))
        self.assertEqual(resized['terminal_size'], {'rows': 35, 'cols': 110})
        final = tool_result.payload(process_session.run({'action': 'write', 'session_id': identity,
            'stdin': 'hello terminal\n', 'yield_time_ms': 2000}))
        self.assertFalse(final['running'], final)
        text = plain(result['stdout'] + resized['stdout'] + final['stdout'])
        self.assertIn('REPLY:hello terminal', text)
        self.assertIn('SIZE 110 35', text)
        self.assertEqual(final['exit_code'], 7)

    @unittest.skipUnless(os.name == 'nt', 'Windows ConPTY')
    def test_terminal_timeout_kills_descendants(self):
        import psutil
        pidfile = self.root / 'child.pid'
        code = ("import subprocess,sys,time;from pathlib import Path;"
                "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
                f"Path({str(pidfile)!r}).write_text(str(p.pid));time.sleep(60)")
        result = self.run_command(code, tty=True, timeout=1)
        self.assertTrue(result['timed_out'], result)
        pid = int(pidfile.read_text())
        self.assertFalse(psutil.pid_exists(pid))
        self.assertEqual(process_session.active_sessions(), [])

    @unittest.skipUnless(os.name == 'nt', 'Windows ConPTY')
    def test_terminal_cancellation_stops_command_and_releases_resources(self):
        result = self.run_command('import time;time.sleep(30)', tty=True, yield_time_ms=0)
        session = process_session._sessions[result['session_id']]
        self.assertTrue(session.ready.wait(3))
        self.control.event.set()
        self.assertTrue(session.finished.wait(3))
        self.assertEqual(session.status, 'cancelled')
        self.assertEqual(process_session.active_sessions(self.control), [])
        self.control.event.clear()
        with operation_guard.guard('file_ops', {'action': 'write', 'path': str(self.root/'file')}, {}):
            pass

    @unittest.skipUnless(os.name == 'nt', 'Windows ConPTY')
    def test_terminal_startup_failure_is_reported_and_does_not_retain_lease(self):
        args = {'argv': [str(self.root / 'does-not-exist.exe')], 'tty': True, 'cwd': str(self.root)}
        with operation_guard.guard('run_command', args, {}):
            result = tool_result.normalize(run_command.run(args))
        self.assertFalse(result['ok'], result)
        self.assertFalse(result['data']['running'])
        self.assertEqual(process_session.active_sessions(), [])
        with operation_guard.guard('file_ops', {'action': 'write', 'path': str(self.root/'file')}, {}):
            pass

    @unittest.skipUnless(os.name == 'nt', 'Windows ConPTY')
    def test_completed_terminals_do_not_accumulate_native_thread_handles(self):
        import psutil
        process = psutil.Process()
        with patch.dict(process_session._sessions, {}, clear=True):
            self.run_command("print('warmup')", tty=True)
            gc.collect()
            before = process.num_handles()
            for _ in range(20):  # Exercises completed-session retention/eviction.
                self.run_command("print('done')", tty=True)
            gc.collect()
            self.assertLessEqual(process.num_handles(), before + 4)

    def test_disjoint_declared_commands_really_overlap(self):
        sessions = []
        for name in ('one', 'two'):
            folder = self.root / name
            folder.mkdir()
            code = "from pathlib import Path;import time;Path('ready').write_text('ready');time.sleep(30)"
            sessions.append(self.run_command(code, cwd=str(folder), resources={'write': [str(folder)]}, yield_time_ms=0))
        self.assertEqual(len(process_session.active_sessions()), 2)
        deadline = time.monotonic() + 3
        while not all((self.root / name / 'ready').exists() for name in ('one', 'two')):
            self.assertLess(time.monotonic(), deadline)
            execution.wait(threading.Event(), .02)
        for result in sessions:
            stopped = tool_result.normalize(process_session.run({'action': 'terminate', 'session_id': result['session_id'], 'yield_time_ms': 0}))
            self.assertTrue(stopped['ok'], stopped)

    def test_read_only_declared_commands_share_resources_but_block_writes(self):
        one = self.run_command('import time;time.sleep(30)', resources={'read': [str(self.root)]}, yield_time_ms=0)
        two = self.run_command('import time;time.sleep(30)', resources={'read': [str(self.root)]}, yield_time_ms=0)
        with operation_guard.guard('file_ops', {'action': 'read', 'path': str(self.root / 'file')}, {}):
            pass
        with self.assertRaises(operation_guard.FileConflict):
            with operation_guard.guard('file_ops', {'action': 'write', 'path': str(self.root / 'file')}, {}):
                self.fail('Write overlapped readers')
        self.assertNotEqual(one['session_id'], two['session_id'])

    def test_conflicting_declared_starts_cannot_race_past_lifetime_guard(self):
        barrier = threading.Barrier(2)
        results, errors = [], []
        def start():
            barrier.wait(timeout=3)
            try:
                results.append(self.run_command('import time;time.sleep(30)',
                    resources={'write': [str(self.root)]}, yield_time_ms=0))
            except operation_guard.FileConflict as exc:
                errors.append(exc)
        threads = [threading.Thread(target=contextvars.copy_context().run, args=(start,)) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(3)
            self.assertFalse(thread.is_alive())
        self.assertEqual(len(results), 1)
        self.assertEqual(len(errors), 1)

    def test_scope_normalization_and_parallel_batch_contract(self):
        first = {'cwd': str(self.root), 'resources': {'write': ['one']}}
        second = {'cwd': str(self.root), 'resources': {'write': ['two']}}
        self.assertTrue(operation_guard.parallel_commands([('run_command', first), ('execute_code', second)]))
        self.assertFalse(operation_guard.parallel_commands([('run_command', first), ('run_command', first)]))
        self.assertFalse(operation_guard.parallel_commands([('run_command', {'cwd': str(self.root)})]))
        prepared = operation_guard.prepare('run_command', first)
        self.assertEqual(prepared['resources']['write'], [os.path.normcase(str(self.root / 'one'))])
        for resources in ({}, {'write': []}, {'read': ['*']}, {'write': 'not an array'}, {'bad': ['one']}):
            with self.subTest(resources=resources), self.assertRaises(ValueError):
                operation_guard.command_resources({'cwd': str(self.root), 'resources': resources})

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
