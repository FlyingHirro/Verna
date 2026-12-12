"""Command write sandbox: off by default, fails closed, wraps every command when on.

The kernel part (the restricted token) only runs on Windows; ``python -m tools.write_sandbox
check`` proves it there. These tests cover every decision around it.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import process_session, write_sandbox


class SandboxCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / 'data'
        self.project = self.root / 'work' / 'project'
        self.project.mkdir(parents=True)
        self.saved = {}
        self.granted = []
        patches = [
            patch('tools.toolkit_support.DATA_DIR', self.data),
            patch.object(write_sandbox, 'settings', lambda: {'enabled': self.saved.get('enabled', False),
                                                             'extra_write_roots': self.saved.get('extra', [])}),
            patch.object(write_sandbox, '_icacls_grant', lambda root, sid: self.granted.append((root, sid))),
            patch.dict(os.environ, {'HOME': str(self.root / 'home'), 'USERPROFILE': str(self.root / 'home')}),
        ]
        os.environ.pop(write_sandbox.ENV_OVERRIDE, None)
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def on_windows(self, passed=True):
        """Pretend to be Windows with a self-test that passed (or failed)."""
        for p in (patch.object(write_sandbox, 'on_windows', lambda: True),
                  patch.object(write_sandbox, 'self_test', lambda force=False: (passed, 'mocked'))):
            p.start()
            self.addCleanup(p.stop)


class WrapTests(SandboxCase):
    def test_replay_proves_write_restrictions_and_ignores_extra_roots(self):
        self.on_windows()
        self.saved['extra'] = [str(self.root / 'unrelated')]
        roots = [str(self.project), str(self.root / 'temp')]
        argv = write_sandbox.replay_command(['python', '-V'], *roots)
        self.assertEqual([p for p, _ in self.granted], roots)
        self.assertEqual(argv[-2:], ['python', '-V'])

    def test_replay_has_no_unrestricted_fallback(self):
        self.on_windows(passed=False)
        with self.assertRaises(write_sandbox.SandboxError):
            write_sandbox.replay_command(['python', '-V'], str(self.project), str(self.root / 'temp'))
        self.assertFalse(self.granted)

    def test_off_by_default_commands_are_untouched(self):
        argv, env, note = write_sandbox.wrap(['git', 'status'], str(self.project), {'A': '1'})
        self.assertEqual((argv, env, note), (['git', 'status'], {'A': '1'}, None))
        self.assertEqual(self.granted, [])

    def test_on_but_not_windows_refuses_instead_of_running_uncontained(self):
        self.saved['enabled'] = True
        with patch.object(write_sandbox, 'on_windows', lambda: False):
            with self.assertRaises(write_sandbox.SandboxError) as caught:
                write_sandbox.wrap(['git', 'status'], str(self.project), {})
        self.assertIn('only on Windows', str(caught.exception))

    def test_a_failed_self_test_refuses_every_command(self):
        self.saved['enabled'] = True
        self.on_windows(passed=False)
        with self.assertRaises(write_sandbox.SandboxError) as caught:
            write_sandbox.wrap(['git', 'status'], str(self.project), {})
        self.assertIn('could not prove', str(caught.exception))
        self.assertEqual(self.granted, [])

    def test_contained_command_goes_through_the_isolated_launcher(self):
        self.saved['enabled'] = True
        self.on_windows()
        argv, env, note = write_sandbox.wrap(['npm', 'test'], str(self.project), {'PATH': 'x'})
        self.assertEqual(argv[:4], [sys.executable, '-I', os.path.abspath(write_sandbox.__file__), 'launch'])
        sids, command = write_sandbox.parse_launch(argv[4:])
        self.assertEqual(command, ['npm', 'test'])
        self.assertEqual(len(sids), 2)  # the project and its private temp folder
        self.assertEqual([root for root, _ in self.granted][0], str(self.project))
        self.assertEqual(env['TEMP'], env['TMP'])
        self.assertEqual(Path(env['TEMP']).parent.parent, self.data / 'sandbox')
        self.assertEqual(env['PATH'], 'x')
        self.assertEqual(note, 'writes limited to cwd')

    def test_grants_happen_once_and_sids_differ_per_folder(self):
        self.saved['enabled'] = True
        self.on_windows()
        other = self.root / 'work' / 'other'
        other.mkdir()
        first = write_sandbox.parse_launch(write_sandbox.wrap(['x'], str(self.project), {})[0][4:])[0]
        again = write_sandbox.parse_launch(write_sandbox.wrap(['x'], str(self.project), {})[0][4:])[0]
        elsewhere = write_sandbox.parse_launch(write_sandbox.wrap(['x'], str(other), {})[0][4:])[0]
        self.assertEqual(first, again)
        self.assertEqual(len(self.granted), 4)  # project + temp, other + temp; nothing granted twice
        self.assertFalse(set(first) & set(elsewhere))  # a command in one project cannot write the other
        for sid in first + elsewhere:
            self.assertRegex(sid, r'^S-1-5-21-\d+-\d+-\d+-\d+$')

    def test_a_subfolder_of_a_granted_project_uses_the_projects_grant(self):
        self.saved['enabled'] = True
        self.on_windows()
        web = self.project / 'web'
        web.mkdir()
        project_sids = write_sandbox.parse_launch(write_sandbox.wrap(['x'], str(self.project), {})[0][4:])[0]
        web_sids = write_sandbox.parse_launch(write_sandbox.wrap(['x'], str(web), {})[0][4:])[0]
        self.assertEqual(project_sids, web_sids)
        self.assertEqual(len(self.granted), 2)

    def test_broad_folders_are_never_made_writable(self):
        self.saved['enabled'] = True
        self.on_windows()
        home = self.root / 'home'
        home.mkdir()
        for folder in (home, self.root, Path(self.root.anchor), self.data / 'sandbox'):
            with self.subTest(folder=str(folder)):
                with self.assertRaises(write_sandbox.SandboxError):
                    write_sandbox.wrap(['x'], str(folder), {})
        self.assertEqual(self.granted, [])

    def test_extra_write_roots_are_added_when_valid(self):
        self.saved['enabled'] = True
        self.on_windows()
        cache = self.root / 'work' / 'cache'
        cache.mkdir()
        self.saved['extra'] = [str(cache), str(self.root / 'missing'), str(self.root)]
        argv, _, note = write_sandbox.wrap(['x'], str(self.project), {})
        self.assertEqual(len(write_sandbox.parse_launch(argv[4:])[0]), 3)  # project, cache, temp
        self.assertEqual([root for root, _ in self.granted][:2], [str(self.project), str(cache)])
        self.assertIn('extra_write_roots', note)

    def test_environment_switch_overrides_the_setting(self):
        with patch.dict(os.environ, {write_sandbox.ENV_OVERRIDE: '1'}):
            self.assertTrue(write_sandbox.enabled())
        self.saved['enabled'] = True
        with patch.dict(os.environ, {write_sandbox.ENV_OVERRIDE: 'off'}):
            self.assertFalse(write_sandbox.enabled())


class LauncherTests(unittest.TestCase):
    def test_parse_launch(self):
        self.assertEqual(write_sandbox.parse_launch(['--sid', 'S-1', '--sid', 'S-2', '--', 'a', '--sid']),
                         (['S-1', 'S-2'], ['a', '--sid']))
        for bad in ([], ['--', 'a'], ['--sid', 'S-1'], ['--sid', 'S-1', '--'], ['--sid', 'S-1', 'a']):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                write_sandbox.parse_launch(bad)

    def test_the_launcher_imports_nothing_from_verna(self):
        """It runs with python -I from the command's folder: a project file must not shadow an import."""
        source = Path(write_sandbox.__file__).read_text(encoding='utf-8')
        launcher = source.split('# ---------------------------------------------------------------------------'
                                ' inside Verna')[0]
        self.assertNotIn('from tools', launcher)
        self.assertNotIn('from App', launcher)

    def test_self_test_reports_failure_off_windows(self):
        with patch.object(write_sandbox, 'on_windows', lambda: False):
            self.assertEqual(write_sandbox.self_test(force=True)[0], False)


class ProcessSessionTests(SandboxCase):
    def test_commands_start_wrapped_when_contained(self):
        started = []

        def fake_wrap(argv, cwd, env):
            return ['launcher', '--', *argv], {**env, 'TEMP': 't'}, 'writes limited to cwd'

        class Done(Exception):
            pass

        def fake_process(argv, **kwargs):
            started.append((argv, kwargs['env'].get('TEMP')))
            raise Done

        with patch.object(write_sandbox, 'wrap', fake_wrap), \
                patch.object(process_session, 'owned_process', fake_process):
            report = process_session.launch([sys.executable, '-c', 'pass'], str(self.project), dict(os.environ),
                                            30, {})
        self.assertEqual(started, [(['launcher', '--', sys.executable, '-c', 'pass'], 't')])
        self.assertEqual(report['sandbox'], 'writes limited to cwd')

    def test_a_refused_command_never_starts(self):
        def refuse(argv, cwd, env):
            raise write_sandbox.SandboxError('could not prove containment')

        with patch.object(write_sandbox, 'wrap', refuse), \
                patch.object(process_session, 'owned_process', side_effect=AssertionError('started')):
            with self.assertRaises(PermissionError):
                process_session.launch(['git', 'status'], str(self.project), {}, 30, {})

    def test_a_refusal_is_a_blocked_tool_result(self):
        from tools import registry, tool_result
        self.saved['enabled'] = True
        with patch.object(write_sandbox, 'on_windows', lambda: False):
            result = tool_result.normalize(registry.dispatch('run_command', {
                'argv': [sys.executable, '-c', 'pass'], 'cwd': str(self.project)}))
        self.assertEqual(result['status'], 'blocked')
        self.assertIn('only on Windows', str(result))


if __name__ == '__main__':
    unittest.main()
