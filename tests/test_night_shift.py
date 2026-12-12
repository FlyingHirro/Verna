"""Night shift: keep finished tasks as replay cases, replay them overnight, summarise in the morning.

No model, GPU or network: the replay runner is a scripted fake. Git runs on temp repos; the
grader really runs (``python -m unittest`` on a two-file project).
"""
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from App.cli import args as cli_args
from tests.test_tui_home import FakeSession, temp_settings, text_of

BROKEN = 'def add(a, b):\n    return a - b\n'
FIXED = 'def add(a, b):\n    return a + b\n'
TEST = ('import unittest\nfrom calc import add\n\n\nclass AddTests(unittest.TestCase):\n'
        '    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n')


def git(folder, *args):
    proc = subprocess.run(['git', '-C', str(folder), *args], capture_output=True, text=True)
    if proc.returncode:
        raise AssertionError(f'git {args} failed: {proc.stderr}')
    return proc.stdout.strip()


def make_repo(folder: Path) -> str:
    """A committed project whose test fails until calc.add is fixed; returns HEAD."""
    folder.mkdir(parents=True, exist_ok=True)
    git(folder, 'init', '-q')
    for key, value in (('user.name', 'Test'), ('user.email', 'test@example.com'), ('core.autocrlf', 'false')):
        git(folder, 'config', key, value)
    (folder / 'calc.py').write_bytes(BROKEN.encode())
    (folder / 'tests').mkdir()
    (folder / 'tests' / 'test_calc.py').write_bytes(TEST.encode())
    git(folder, 'add', '-A')
    git(folder, 'commit', '-q', '-m', 'start')
    return git(folder, 'rev-parse', 'HEAD')


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class StoreMixin:
    """A temp workspace database and replays folder for each test."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='verna-night-')
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name).resolve()
        from tools import workspace_store
        patcher = patch.object(workspace_store, 'DB_PATH', self.temp / 'workspace.sqlite3')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = self.temp / 'replays'
        self.repo = self.temp / 'project'

    def finished_task(self, folder, conversation_id=7, status='completed', changed=('calc.py',), **extra):
        from tools import workspace_store
        record = {'conversation_id': conversation_id, 'objective': 'Fix calc.add so the tests pass',
                  'status': status, 'started': time.time(), 'finished': time.time(),
                  'autonomous': False, 'thinking': None,
                  'ledger': {'files_changed': [str(Path(folder) / name) for name in changed],
                             'checks': [], 'uncovered': [], 'commands': 0, 'failed_commands': 0,
                             'failed_changes': 0}, **extra}
        return workspace_store.save('task', record)


class KeepTests(StoreMixin, unittest.TestCase):
    def test_keep_saves_request_start_commit_grader_and_final_hashes(self):
        from App import night_shift
        head = make_repo(self.repo)
        task = self.finished_task(self.repo)
        (self.repo / 'calc.py').write_bytes(FIXED.encode())  # What the task did.
        case = night_shift.keep_case(7, self.repo, note='first replay', root=self.root)
        self.assertEqual(case['request'], 'Fix calc.add so the tests pass')
        self.assertEqual(case['task_id'], task['id'])
        self.assertEqual(case['note'], 'first replay')
        self.assertEqual(Path(case['repo']), self.repo)
        self.assertEqual(Path(case['folder']), self.repo)
        self.assertEqual(case['commit'], head)
        self.assertEqual(case['head'], head)
        self.assertTrue(case['start_commit_reliable'])
        self.assertEqual(case['files_changed'], ['calc.py'])
        self.assertEqual(case['grader'], {'command': 'python -m unittest discover -s tests',
                                          'hashes': {'calc.py': sha(FIXED)}})
        saved = json.loads((self.root / 'cases' / case['id'] / 'case.json').read_text(encoding='utf-8'))
        self.assertEqual(saved, case)
        self.assertEqual([c['id'] for c in night_shift.load_cases(self.root)], [case['id']])

    def test_other_dirty_files_make_the_start_commit_uncertain(self):
        from App import night_shift
        head = make_repo(self.repo)
        self.finished_task(self.repo)
        (self.repo / 'calc.py').write_bytes(FIXED.encode())
        (self.repo / 'notes.txt').write_text('not from the task\n')
        case = night_shift.keep_case(7, self.repo, root=self.root)
        self.assertEqual(case['commit'], head)
        self.assertFalse(case['start_commit_reliable'])
        self.assertEqual(case['files_changed'], ['calc.py'])

    def test_a_commit_after_the_task_started_makes_it_uncertain_and_keeps_head(self):
        from App import night_shift
        make_repo(self.repo)
        self.finished_task(self.repo, started=time.time() - 3600)
        (self.repo / 'calc.py').write_bytes(FIXED.encode())
        git(self.repo, 'commit', '-q', '-am', 'fix')
        head = git(self.repo, 'rev-parse', 'HEAD')
        case = night_shift.keep_case(7, self.repo, root=self.root)
        self.assertEqual((case['commit'], case['head']), (head, head))
        self.assertFalse(case['start_commit_reliable'])

    def test_refuses_outside_a_git_repository(self):
        from App import night_shift
        folder = self.temp / 'plain'
        folder.mkdir()
        self.finished_task(folder)
        with self.assertRaises(night_shift.KeepError) as caught:
            night_shift.keep_case(7, folder, root=self.root)
        self.assertIn('not a git repository', str(caught.exception))
        message = night_shift.keep_command(7, folder, root=self.root)
        self.assertIn('not a git repository', message)
        self.assertFalse((self.root / 'cases').exists())

    def test_refuses_without_a_finished_task(self):
        from App import night_shift
        make_repo(self.repo)
        self.finished_task(self.repo, status='running')
        self.finished_task(self.repo, conversation_id=8)  # Another conversation's task.
        with self.assertRaises(night_shift.KeepError) as caught:
            night_shift.keep_case(7, self.repo, root=self.root)
        self.assertIn('No finished task', str(caught.exception))
        with self.assertRaises(night_shift.KeepError):
            night_shift.keep_case(None, self.repo, root=self.root)

    def test_keeps_the_latest_finished_task(self):
        from App import night_shift
        make_repo(self.repo)
        self.finished_task(self.repo, objective='older')
        time.sleep(0.01)
        newer = self.finished_task(self.repo, status='incomplete', objective='newer')
        time.sleep(0.01)
        self.finished_task(self.repo, status='cancelled', objective='cancelled one')
        (self.repo / 'calc.py').write_bytes(FIXED.encode())
        case = night_shift.keep_case(7, self.repo, root=self.root)
        self.assertEqual((case['task_id'], case['request']), (newer['id'], 'newer'))

    def test_refuses_a_task_already_kept(self):
        from App import night_shift
        make_repo(self.repo)
        self.finished_task(self.repo)
        (self.repo / 'calc.py').write_bytes(FIXED.encode())
        case = night_shift.keep_case(7, self.repo, root=self.root)
        with self.assertRaises(night_shift.KeepError) as caught:
            night_shift.keep_case(7, self.repo, root=self.root)
        self.assertIn(case['id'], str(caught.exception))

    def test_keep_command_reports_the_case(self):
        from App import night_shift
        make_repo(self.repo)
        self.finished_task(self.repo)
        (self.repo / 'calc.py').write_bytes(FIXED.encode())
        message = night_shift.keep_command(7, self.repo, 'note', root=self.root)
        case = night_shift.load_cases(self.root)[0]
        self.assertIn(case['id'], message)
        self.assertIn('python -m unittest discover -s tests', message)
        self.assertIn('verna --replay', message)

    def test_grader_detection(self):
        from App import night_shift
        folder = self.temp / 'g'
        folder.mkdir()
        self.assertIsNone(night_shift.detect_grader(folder))
        (folder / 'package.json').write_text(json.dumps({'scripts': {'test': 'echo "Error: no test specified" && exit 1'}}))
        self.assertIsNone(night_shift.detect_grader(folder))
        (folder / 'package.json').write_text(json.dumps({'scripts': {'test': 'vitest run'}}))
        self.assertEqual(night_shift.detect_grader(folder), 'npm test')
        (folder / 'tests').mkdir()
        (folder / 'tests' / 'test_x.py').write_text('import unittest\n')
        self.assertEqual(night_shift.detect_grader(folder), 'python -m unittest discover -s tests')
        (folder / 'tests' / 'test_y.py').write_text('import pytest\n')
        self.assertEqual(night_shift.detect_grader(folder), 'python -m pytest -q')
        (folder / 'tests' / 'test_y.py').unlink()
        (folder / 'pyproject.toml').write_text('[tool.pytest.ini_options]\naddopts = "-q"\n')
        self.assertEqual(night_shift.detect_grader(folder), 'python -m pytest -q')

    def test_refuses_without_a_test_command(self):
        from App import night_shift
        make_repo(self.repo)
        git(self.repo, 'rm', '-rq', 'tests')
        git(self.repo, 'commit', '-qm', 'no tests')
        self.finished_task(self.repo)
        with self.assertRaises(night_shift.KeepError) as caught:
            night_shift.keep_case(7, self.repo, root=self.root)
        self.assertIn('test command', str(caught.exception))


class ReplayTests(StoreMixin, unittest.TestCase):
    def keep(self):
        from App import night_shift
        head = make_repo(self.repo)
        self.finished_task(self.repo)
        (self.repo / 'calc.py').write_bytes(FIXED.encode())
        case = night_shift.keep_case(7, self.repo, root=self.root)
        git(self.repo, 'commit', '-qam', 'the fix')  # The user moves on; replays still start at `head`.
        return case, head

    def test_replay_runs_in_a_worktree_at_the_commit_grades_and_cleans_up(self):
        from App import night_shift
        case, head = self.keep()
        seen = {}

        def runner(replayed, folder, timeout):
            folder = Path(folder)
            seen.update(folder=folder, request=replayed['request'], timeout=timeout,
                        head=git(folder, 'rev-parse', 'HEAD'),
                        calc=(folder / 'calc.py').read_text(),
                        worktrees=git(self.repo, 'worktree', 'list'))
            (folder / 'calc.py').write_bytes(FIXED.encode())
            return {'rounds': 4, 'output_tokens': 1234, 'tool_failures': 1, 'status': 'completed'}

        out = io.StringIO()
        report = night_shift.run_replay(runner=runner, root=self.root, out=out.write, timeout=120)
        self.assertEqual(seen['head'], head)
        self.assertEqual(seen['calc'], BROKEN)
        self.assertEqual(seen['request'], case['request'])
        self.assertEqual(seen['timeout'], 120)
        self.assertIn(str(seen['folder'].name), seen['worktrees'])
        self.assertFalse(seen['folder'].exists())
        self.assertEqual(len(git(self.repo, 'worktree', 'list').splitlines()), 1)
        self.assertEqual((self.repo / 'calc.py').read_text(), FIXED)  # The user's checkout is untouched.
        result = report['cases'][0]
        self.assertEqual(result['case'], case['id'])
        self.assertTrue(result['passed'])
        self.assertEqual(result['grader_exit'], 0)
        self.assertEqual((result['rounds'], result['output_tokens'], result['tool_failures']), (4, 1234, 1))
        self.assertTrue(result['same_files'])
        self.assertIsInstance(result['seconds'], float)
        self.assertRegex(report['harness_revision'], r'^[0-9a-f]{40}$')
        self.assertEqual(report['summary']['passed'], 1)
        self.assertEqual(report['summary']['total'], 1)
        self.assertEqual(report['summary']['output_tokens'], 1234)
        files = list((self.root / 'reports').glob('*.json'))
        self.assertEqual(len(files), 1)
        self.assertEqual(json.loads(files[0].read_text(encoding='utf-8')), report)
        printed = out.getvalue()
        self.assertIn('Night shift: 1/1 passed', printed)
        self.assertIn(str(files[0]), printed)
        self.assertIn('PASS', printed)

    def test_failed_grade_and_runner_errors_are_recorded(self):
        from App import night_shift
        case, _head = self.keep()
        folders = []

        def lazy(replayed, folder, timeout):
            folders.append(Path(folder))
            return {'rounds': 2, 'output_tokens': None, 'tool_failures': 0}

        report = night_shift.run_replay(runner=lazy, root=self.root, out=lambda text: None)
        result = report['cases'][0]
        self.assertFalse(result['passed'])
        self.assertNotEqual(result['grader_exit'], 0)
        self.assertFalse(result['same_files'])
        self.assertIsNone(report['summary']['output_tokens'])

        def broken(replayed, folder, timeout):
            folders.append(Path(folder))
            raise RuntimeError('model server down')

        report = night_shift.run_replay(runner=broken, root=self.root, out=lambda text: None)
        result = report['cases'][0]
        self.assertFalse(result['passed'])
        self.assertIn('model server down', result['error'])
        self.assertTrue(all(not folder.exists() for folder in folders))
        self.assertEqual(len(git(self.repo, 'worktree', 'list').splitlines()), 1)

    def test_green_suite_cannot_hide_a_crash_incomplete_work_or_a_different_solution(self):
        from App import night_shift
        case, _ = self.keep()
        case['commit'] = git(self.repo, 'rev-parse', 'HEAD')
        case['grader']['hashes'] = {'mul.py': sha('def mul(a, b): return a * b')}

        def crash(*args):
            raise RuntimeError('offline')

        def alternative(case, folder, timeout):
            (folder / 'mul.py').write_text('def mul(a,b): return b*a')
            return {'status': 'completed'}

        for runner, verdict in [(crash, 'error'), (lambda *_: {'status': 'incomplete'}, 'failed'),
                                (alternative, 'inconclusive')]:
            row = night_shift.replay_case(case, runner)
            self.assertTrue(row['tests_passed'])
            self.assertFalse(row['passed'])
            self.assertEqual(row['verdict'], verdict)

    def test_limit_and_case_select_cases(self):
        from App import night_shift
        case, _head = self.keep()
        other = dict(case, id='20200101-000000-other', task_id='other')
        (self.root / 'cases' / other['id']).mkdir(parents=True)
        (self.root / 'cases' / other['id'] / 'case.json').write_text(json.dumps(other))
        ran = []

        def runner(replayed, folder, timeout):
            ran.append(replayed['id'])
            return {}

        night_shift.run_replay(runner=runner, root=self.root, out=lambda text: None, limit=1)
        self.assertEqual(len(ran), 1)
        ran.clear()
        night_shift.run_replay(runner=runner, root=self.root, out=lambda text: None, case_id=other['id'])
        self.assertEqual(ran, [other['id']])
        with self.assertRaises(KeyError):
            night_shift.run_replay(runner=runner, root=self.root, out=lambda text: None, case_id='nope')

    def test_missing_commit_is_a_failed_case_not_a_crash(self):
        from App import night_shift
        case, _head = self.keep()
        broken = dict(case, commit='0' * 40)
        (self.root / 'cases' / case['id'] / 'case.json').write_text(json.dumps(broken))
        report = night_shift.run_replay(runner=lambda *a: {}, root=self.root, out=lambda text: None)
        self.assertFalse(report['cases'][0]['passed'])
        self.assertIn('worktree', report['cases'][0]['error'])

    def test_isolation_failure_never_falls_back_to_unrestricted_grading(self):
        from App import night_shift, replay_worker
        make_repo(self.repo)
        self.finished_task(self.repo)
        (self.repo / 'calc.py').write_bytes(FIXED.encode())
        case = night_shift.keep_case(7, self.repo, root=self.root)
        with patch.object(replay_worker, 'isolated_process', side_effect=RuntimeError('no containment')) as launch:
            result = night_shift.replay_case(case, replay_worker.run)
        self.assertEqual(launch.call_count, 1)
        self.assertEqual(result['verdict'], 'error')
        self.assertIn('no containment', result['error'])
        self.assertIsNone(result['grader_exit'])

    def test_worktree_confirm_approves_only_actions_inside(self):
        from App import night_shift
        folder = self.temp / 'tree'
        folder.mkdir()
        confirm = night_shift.worktree_confirm(folder)
        self.assertTrue(confirm('file_ops', {'action': 'write', 'path': str(folder / 'a.py')}))
        self.assertTrue(confirm('file_ops', {'action': 'write', 'path': 'sub/a.py'}))
        self.assertTrue(confirm('run_command', {'command': 'python -m pytest'}))
        self.assertTrue(confirm('run_tests', {'project': str(folder)}))
        self.assertFalse(confirm('file_ops', {'action': 'write', 'path': str(self.temp / 'outside.py')}))
        self.assertFalse(confirm('file_ops', {'action': 'move', 'path': str(folder / 'a'),
                                              'destination': str(self.temp / 'b')}))
        self.assertFalse(confirm('run_command', {'command': 'dir', 'cwd': str(self.temp)}))
        self.assertFalse(confirm('send_email', {'to': 'someone@example.com'}))
        self.assertFalse(confirm('file_ops', {'action': 'write', 'path': '../escape.py'}))


class ReportTextTests(StoreMixin, unittest.TestCase):
    def report(self, started, passed, total, seconds, tokens):
        return {'started': started, 'summary': {'passed': passed, 'total': total, 'seconds': seconds,
                                                 'output_tokens': tokens}}

    def test_summary_line_compares_with_the_previous_report(self):
        from App import night_shift
        today = self.report('2026-12-02T03:00:05', 7, 8, 312.4, 41234)
        yesterday = self.report('2026-12-01T03:00:00', 7, 8, 344.0, 40000)
        self.assertEqual(night_shift.summary_line(today, yesterday),
                         'Night shift: 7/8 passed · 312 s · 41.2k out tokens (vs 7/8, 344 s yesterday)')
        self.assertEqual(night_shift.summary_line(today), 'Night shift: 7/8 passed · 312 s · 41.2k out tokens')
        self.assertEqual(night_shift.summary_line(self.report('2026-12-02T03:00:05', 2, 2, 9.6, None)),
                         'Night shift: 2/2 passed · 10 s')
        older = self.report('2026-11-28T03:00:00', 6, 8, 400, 1)
        self.assertEqual(night_shift.summary_line(today, older),
                         'Night shift: 7/8 passed · 312 s · 41.2k out tokens (vs 6/8, 400 s on 28 Nov)')
        same_day = self.report('2026-12-02T01:00:00', 8, 8, 300, 1)
        self.assertIn('(vs 8/8, 300 s earlier today)', night_shift.summary_line(today, same_day))
        self.assertIn('· 950 out tokens', night_shift.summary_line(self.report('2026-12-02T03:00:05', 1, 1, 1, 950)))

    def test_morning_line_only_for_a_report_not_shown_yet(self):
        from App import night_shift
        self.assertEqual(night_shift.morning_line(self.root, None), ('', None))
        reports = self.root / 'reports'
        reports.mkdir(parents=True)
        (reports / '20261201-030000.json').write_text(json.dumps(self.report('2026-12-01T03:00:00', 7, 8, 344, 40000)))
        (reports / '20261202-030005.json').write_text(json.dumps(self.report('2026-12-02T03:00:05', 7, 8, 312.4, 41234)))
        line, name = night_shift.morning_line(self.root, '20261201-030000')
        self.assertEqual(line, 'Night shift: 7/8 passed · 312 s · 41.2k out tokens (vs 7/8, 344 s yesterday)')
        self.assertEqual(name, '20261202-030005')
        self.assertEqual(night_shift.morning_line(self.root, name), ('', None))


class HomeLineTests(StoreMixin, unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        super().setUp()
        self.settings = temp_settings(self)  # The TUI's data folder (and replays) is its parent.

    async def settle(self, app, pilot):
        await pilot.pause()
        await app.workers.wait_for_complete()
        deadline = time.monotonic() + 5
        while app.background_busy() and time.monotonic() < deadline:
            await pilot.pause(0.02)
        await pilot.pause()

    def app(self, session=None):
        from App.tui.app import VernaApp
        return VernaApp(session or FakeSession(), cli_args.Options())

    async def test_home_shows_the_morning_line_once(self):
        reports = self.settings.parent / 'replays' / 'reports'
        reports.mkdir(parents=True)
        for name, started, seconds in (('20261201-030000', '2026-12-01T03:00:00', 344),
                                       ('20261202-030005', '2026-12-02T03:00:05', 312.4)):
            (reports / f'{name}.json').write_text(json.dumps(
                {'started': started, 'summary': {'passed': 7, 'total': 8, 'seconds': seconds, 'output_tokens': 41234}}))
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await self.settle(app, pilot)
            line = app.screen.query_one('#night-shift')
            self.assertTrue(line.display)
            self.assertEqual(text_of(line),
                             'Night shift: 7/8 passed · 312 s · 41.2k out tokens (vs 7/8, 344 s yesterday)')
        self.assertEqual(json.loads(self.settings.read_text(encoding='utf-8'))['night_shift_seen'], '20261202-030005')
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await self.settle(app, pilot)
            self.assertFalse(app.screen.query_one('#night-shift').display)

    async def test_home_without_reports_shows_no_line(self):
        app = self.app()
        async with app.run_test(size=(120, 40)) as pilot:
            await self.settle(app, pilot)
            self.assertFalse(app.screen.query_one('#night-shift').display)

    async def test_keep_command_saves_the_case_from_the_app(self):
        from App.tui.widgets import CommandOutput
        make_repo(self.repo)
        self.finished_task(self.repo)
        (self.repo / 'calc.py').write_bytes(FIXED.encode())
        session = FakeSession(folder=str(self.repo))
        session.conversation_id = 7
        app = self.app(session)
        async with app.run_test(size=(120, 40)) as pilot:
            await self.settle(app, pilot)
            app.run_command_line('/keep tricky one')
            deadline = time.monotonic() + 10
            while not (app.chat is not None and app.chat.is_mounted
                       and list(app.chat.transcript.query(CommandOutput))):
                if time.monotonic() > deadline:
                    self.fail('no /keep output')
                await pilot.pause(0.05)
            text = '\n'.join(w.text for w in app.chat.transcript.query(CommandOutput))
        cases = list((self.settings.parent / 'replays' / 'cases').glob('*/case.json'))
        self.assertEqual(len(cases), 1)
        case = json.loads(cases[0].read_text(encoding='utf-8'))
        self.assertEqual(case['note'], 'tricky one')
        self.assertIn(case['id'], text)

    def test_keep_is_one_of_the_app_commands(self):
        from App.tui.app import TUI_COMMANDS, MUTATING
        self.assertIn('keep', TUI_COMMANDS)
        self.assertIn('keep', MUTATING)  # Waits for a running turn, so it keeps that task.


class CliTests(unittest.TestCase):
    def test_replay_options(self):
        options = cli_args.parse(['--replay', '--limit', '3', '--case', 'abc'])
        self.assertEqual((options.replay, options.limit, options.case), (True, 3, 'abc'))
        options = cli_args.parse([])
        self.assertEqual((options.replay, options.limit, options.case), (False, None, None))

    def test_replay_help_prints_the_schtasks_command(self):
        from App import night_shift, verna_cli
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, 'stdout', out), patch.object(sys, 'stderr', err):
            code = verna_cli.main(['--replay', '--help'], connect=lambda folder: self.fail('must not connect'))
        self.assertEqual(code, 0)
        if os.name != 'nt':  # A crontab line instead of Task Scheduler.
            self.assertIn(night_shift.cron_line(), out.getvalue())
            self.assertTrue(night_shift.cron_line().startswith('0 3 * * * '))
            return
        command = night_shift.schtasks_command()
        self.assertIn(command, out.getvalue())
        self.assertIn('/ST 03:00', command)
        self.assertIn('/SC DAILY', command)
        self.assertIn('verna.cmd', command)
        self.assertIn('--replay', command)

    def test_main_replay_runs_the_night_shift_without_connecting(self):
        from App import verna_cli
        calls = []

        def fake_main(**kwargs):
            calls.append(kwargs)
            kwargs['out'].write('Night shift: 1/1 passed · 3 s\n')
            return 0

        out = io.StringIO()
        with patch('App.night_shift.main', fake_main), patch.object(sys, 'stdout', out):
            code = verna_cli.main(['--replay', '--limit', '2'], connect=lambda folder: self.fail('must not connect'),
                                  engine_log=io.StringIO())
        self.assertEqual(code, 0)
        self.assertEqual((calls[0]['limit'], calls[0]['case_id']), (2, None))
        self.assertIn('Night shift: 1/1 passed', out.getvalue())


from tests.inference_isolation import isolate_module
isolate_module(globals())
