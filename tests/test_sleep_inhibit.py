"""Verna blocks system sleep while a turn runs.

2026-12-11: during a long autonomous turn on Strata, the desktop's idle timer asked
logind to suspend three times. Each try made the GPU driver evict VRAM into a RAM
that the model had filled, failed with "Cannot allocate memory" and paused the GPU
for 20-30 s. Five minutes after the third, the amdgpu scheduler firmware (MES) hung
and only a reboot cleared it. logind rejects Suspend outright while a strong
'block' sleep inhibitor is held ('block-weak' would let the same user override it).
"""
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tools import action_log, sleep_inhibit


def answer(text='Done'):
    return {'message': {'role': 'assistant', 'content': text}}


class Lifecycle(unittest.TestCase):
    def setUp(self):
        self.process = Mock()
        patcher = patch.object(sleep_inhibit, '_start', return_value=self.process)
        self.start = patcher.start()
        self.addCleanup(patcher.stop)

    def test_turn_blocks_sleep_until_it_ends(self):
        audit = tempfile.TemporaryDirectory()
        self.addCleanup(audit.cleanup)
        with patch.object(action_log, 'DB_PATH', Path(audit.name) / 'a.sqlite3'):
            from App.verna_core import VernaCore
            core = VernaCore(None, persistir=False, confirm=lambda n, a: True)
            during = []

            def model(*args, **kwargs):
                during.append((self.start.call_count, self.process.stdin.close.called))
                return answer()
            with patch.object(core, '_consultar_com_recuperacao', side_effect=model):
                core.enviar_mensagem('hi')
        self.assertEqual(during, [(1, False)])  # Held while the model works...
        self.process.stdin.close.assert_called_once()  # ...and released when the turn ends.

    def test_nested_and_concurrent_holders_share_one_inhibitor(self):
        inside, release = threading.Event(), threading.Event()

        def other_turn():
            with sleep_inhibit.keep_awake():
                inside.set()
                release.wait(5)
        with sleep_inhibit.keep_awake():
            with sleep_inhibit.keep_awake():  # A sub-agent's turn inside this one.
                worker = threading.Thread(target=other_turn)
                worker.start()
                self.assertTrue(inside.wait(5))
            self.process.stdin.close.assert_not_called()
            release.set()
            worker.join(5)
            self.process.stdin.close.assert_not_called()
        self.start.assert_called_once()
        self.process.stdin.close.assert_called_once()

    def test_a_turn_that_raises_still_releases(self):
        with self.assertRaises(KeyError):
            with sleep_inhibit.keep_awake():
                raise KeyError('x')
        self.process.stdin.close.assert_called_once()
        self.assertEqual(sleep_inhibit._holders, 0)


class Start(unittest.TestCase):
    def test_asks_logind_for_a_strong_sleep_block(self):
        with patch.object(sleep_inhibit.os, 'name', 'posix'), \
                patch.object(sleep_inhibit.shutil, 'which', return_value='/usr/bin/systemd-inhibit'), \
                patch.object(sleep_inhibit.os.path, 'isdir', return_value=True), \
                patch.object(sleep_inhibit.subprocess, 'Popen') as popen:
            with sleep_inhibit.keep_awake():
                pass
        args, options = popen.call_args
        self.assertEqual(args[0][:3], ['/usr/bin/systemd-inhibit', '--what=sleep', '--mode=block'])
        self.assertEqual(options['stdin'], subprocess.PIPE)  # Verna dying closes it: no stale lock.
        self.assertTrue(options['start_new_session'])  # Ctrl+C in a terminal doesn't end it early.

    def test_without_systemd_it_does_nothing(self):
        with patch.object(sleep_inhibit.shutil, 'which', return_value=None), \
                patch.object(sleep_inhibit.subprocess, 'Popen') as popen:
            with sleep_inhibit.keep_awake():
                pass
        popen.assert_not_called()

    def test_a_failed_start_never_breaks_the_turn(self):
        with patch.object(sleep_inhibit.os, 'name', 'posix'), \
                patch.object(sleep_inhibit.shutil, 'which', return_value='/usr/bin/systemd-inhibit'), \
                patch.object(sleep_inhibit.os.path, 'isdir', return_value=True), \
                patch.object(sleep_inhibit.subprocess, 'Popen', side_effect=RuntimeError('no')):
            with sleep_inhibit.keep_awake():
                ran = True
        self.assertTrue(ran)
        self.assertEqual(sleep_inhibit._holders, 0)


def listed():
    out = subprocess.run(['systemd-inhibit', '--list', '--no-pager', '--no-legend'],
                         capture_output=True, text=True, timeout=10)
    return out.returncode == 0, any('Verna' in line and 'sleep' in line and 'block' in line
                                    for line in out.stdout.splitlines())


@unittest.skipUnless(shutil.which('systemd-inhibit') and os.path.isdir('/run/systemd/system'), 'needs logind')
class Logind(unittest.TestCase):
    def wait_for(self, expected):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            ok, present = listed()
            if not ok:
                self.skipTest('cannot list inhibitors here')
            if present == expected:
                return True
            time.sleep(.05)
        return False

    def test_logind_holds_the_lock_only_during_the_turn(self):
        probe = subprocess.run(['systemd-inhibit', '--what=sleep', '--mode=block', 'true'],
                               capture_output=True, timeout=10)
        if probe.returncode:
            self.skipTest('logind does not grant a strong sleep lock to this session')
        with sleep_inhibit.keep_awake():
            self.assertTrue(self.wait_for(True), 'logind lists no Verna sleep block')
        self.assertTrue(self.wait_for(False), 'the Verna sleep block outlived the turn')


if __name__ == '__main__':
    unittest.main()
