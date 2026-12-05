"""The autonomous-run sandbox: where effects may land, and what happens at the boundary."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from tools import action_log, process_session, registry, sandbox, tool_result, workspace_store
from tools.owned_process import owned_process


def response(name=None, args=None, text='Done'):
    return {'message': {'role': 'assistant', 'content': '' if name else text,
                        **({'tool_calls': [{'function': {'name': name, 'arguments': args}}]} if name else {})}}


def finish(text='Done'):
    return response('concluir_tarefa_autonoma', {'resumo': text, 'status': 'completed'})


class Folders(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.project = self.base / 'project'
        self.project.mkdir()
        self.outside = self.base / 'elsewhere'
        self.outside.mkdir()
        store = patch.object(workspace_store, 'DB_PATH', self.base / 'workspace.sqlite3')
        store.start()
        self.addCleanup(store.stop)
        env = patch.dict(os.environ, {'VERNA_SANDBOX': ''})
        env.start()
        self.addCleanup(env.stop)


class RootTests(Folders):
    def test_a_project_folder_is_a_root_and_broad_or_own_folders_are_not(self):
        self.assertIsNone(sandbox.unsafe_root(str(self.project)))
        self.assertIn('no project folder', sandbox.unsafe_root(None))
        self.assertIn('does not exist', sandbox.unsafe_root(str(self.base / 'missing')))
        self.assertIn('home folder', sandbox.unsafe_root(str(Path.home())))
        self.assertIn('drive root', sandbox.unsafe_root(os.path.abspath(os.sep)))
        self.assertIn("Verna's own", sandbox.unsafe_root(registry.APP_ROOT))
        self.assertIn("Verna's own", sandbox.unsafe_root(os.path.join(registry.APP_ROOT, 'tools')))
        self.assertIn('temp folder', sandbox.unsafe_root(tempfile.gettempdir()))
        with patch.dict(os.environ, {'VERNA_DATA_DIR': str(self.project)}), \
                patch('tools.toolkit_support.DATA_DIR', self.project):
            self.assertIn('data folder', sandbox.unsafe_root(str(self.project)))

    def test_an_unsafe_folder_gets_a_scratch_root_and_says_why(self):
        box = sandbox.open_run(str(self.project), 'conv-1')
        self.assertFalse(box.scratch)
        self.assertEqual(box.root, registry._real(str(self.project)))
        scratch = sandbox.open_run(str(Path.home()), 'conv/../2')
        self.assertTrue(scratch.scratch)
        self.assertTrue(os.path.isdir(scratch.root))
        self.assertEqual(os.path.dirname(scratch.root), os.path.dirname(sandbox.open_run(None, '..').root))
        self.assertNotEqual(os.path.basename(sandbox.open_run(None, '..').root), '..')
        self.assertIn('home folder', scratch.reason)
        self.assertIn(scratch.shown, sandbox.note(scratch))


class SettingTests(Folders):
    def test_on_by_default_saved_off_and_the_environment_wins(self):
        self.assertTrue(sandbox.enabled())
        self.assertFalse(sandbox.set_enabled(False))
        self.assertFalse(sandbox.enabled())
        with patch.dict(os.environ, {'VERNA_SANDBOX': 'on'}):
            self.assertTrue(sandbox.enabled())
            self.assertTrue(sandbox.state()['locked'])
        sandbox.set_enabled(True)
        with patch.dict(os.environ, {'VERNA_SANDBOX': 'off'}):
            self.assertFalse(sandbox.enabled())

    def test_an_unreadable_store_keeps_the_sandbox_on(self):
        with patch.object(workspace_store, 'get', side_effect=OSError('locked')):
            self.assertTrue(sandbox.enabled())


class PolicyTests(Folders):
    def setUp(self):
        super().setUp()
        self.box = sandbox.open_run(str(self.project))

    def check(self, name, args):
        return sandbox.check(name, args, self.box)

    def inside(self, *parts):
        return str(self.project.joinpath(*parts))

    def test_reads_searches_and_internal_state_are_allowed(self):
        for name, args in (('file_ops', {'action': 'read', 'path': str(self.outside / 'x.txt')}),
                           ('file_ops', {'action': 'grep', 'path': str(self.outside), 'regex': 'x'}),
                           ('web_search', {'query': 'x'}), ('fetch_page', {'url': 'https://example.com'}),
                           ('browser', {'action': 'open', 'url': 'https://example.com'}),
                           ('memory', {'action': 'search', 'query': 'x'}), ('clipboard', {'acao': 'get'}),
                           ('desktop', {'action': 'screenshot'}), ('update_plan', {'plan': []}),
                           ('save_note', {'content': 'x'}), ('verify_artifact', {'path': self.inside('a')})):
            self.assertIsNone(self.check(name, args), name)

    def test_file_writes_stay_inside_the_root(self):
        self.assertIsNone(self.check('file_ops', {'action': 'write', 'path': self.inside('src', 'a.py')}))
        self.assertIsNone(self.check('write_file', {'path': self.inside('out.csv')}))
        self.assertIsNone(self.check('file_ops', {'action': 'move', 'path': self.inside('a'),
                                                  'destination': self.inside('b')}))
        for args in ({'action': 'write', 'path': str(self.outside / 'a.txt')},
                     {'action': 'edit', 'path': self.inside('..', 'elsewhere', 'a.txt')},
                     {'action': 'move', 'path': self.inside('a'), 'destination': str(self.outside / 'a')},
                     {'action': 'delete', 'path': str(self.project)},
                     {'action': 'write'}):
            self.assertIsNotNone(self.check('file_ops', args), args)
        self.assertIn('only inside', self.check('write_file', {'path': str(self.outside / 'a')}))

    def test_files_that_steer_later_runs_are_refused_even_inside(self):
        for parts in (('VERNA.md',), ('AGENTS.md',), ('sub', 'CLAUDE.md'), ('.git', 'config'),
                      ('.git', 'hooks', 'pre-commit'), ('vendor', 'lib', '.git', 'hooks', 'post-checkout')):
            reason = self.check('file_ops', {'action': 'write', 'path': self.inside(*parts)})
            self.assertIn('steer', reason or '', parts)
        self.assertIsNone(self.check('file_ops', {'action': 'write', 'path': self.inside('.github', 'x.yml')}))

    def test_commands_must_start_inside_the_root(self):
        self.assertIsNone(self.check('run_command', {'argv': ['python', '-V'], 'cwd': str(self.project)}))
        self.assertIsNone(self.check('execute_code', {'language': 'python', 'code': '1', 'cwd': self.inside('sub')}))
        self.assertIsNone(self.check('run_tests', {'project': str(self.project)}))
        self.assertIn('must run inside', self.check('run_command', {'argv': ['dir'], 'cwd': str(self.outside)}))
        self.assertIn('unknown folder', self.check('execute_code', {'language': 'python', 'code': '1'}))

    def test_tools_that_act_outside_the_root_are_refused(self):
        for name, args in (('desktop', {'action': 'click', 'x': 1, 'y': 1}), ('desktop_open', {'path': 'a'}),
                           ('open_app', {'name': 'notepad'}), ('clipboard', {'acao': 'set', 'texto': 'x'}),
                           ('download_file', {'url': 'https://example.com/a.zip'}),
                           ('mcp', {'action': 'call_tool', 'server': 's', 'tool': 't'}),
                           ('memory', {'action': 'save', 'key': 'k', 'value': 'v'}),
                           ('routines', {'action': 'create', 'prompt': 'x'}), ('reminders', {'acao': 'criar'}),
                           ('spotify', {'action': 'play'}), ('gmail_manager', {'action': 'send'}),
                           ('some_generated_tool', {})):
            self.assertIsNotNone(self.check(name, args), name)

    def test_process_sessions_are_driven_only_when_started_in_the_sandbox(self):
        self.assertIsNone(self.check('process_session', {'session_id': 'x', 'action': 'poll'}))
        with patch('tools.process_session.origin', return_value={'tool': 'run_command', 'args': {}}):
            self.assertIsNotNone(self.check('process_session', {'session_id': 'x', 'action': 'write'}))
        with patch('tools.process_session.origin', return_value={'tool': 'run_command', 'args': {},
                                                                 'sandboxed': True}):
            self.assertIsNone(self.check('process_session', {'session_id': 'x', 'action': 'terminate'}))

    def test_refusals_count_down_to_the_stop(self):
        self.assertIn('2 more', sandbox.refusal_message('x', 1))
        self.assertIn('last allowed', sandbox.refusal_message('x', sandbox.MAX_STRIKES))


class ConfinementTests(Folders):
    def setUp(self):
        super().setUp()
        self.box = sandbox.open_run(str(self.project))

    def test_confined_environment_drops_credentials_and_redirects_temp(self):
        env = {'PATH': 'p', 'GITHUB_TOKEN': 't', 'OPENAI_API_KEY': 'k', 'AWS_SECRET_ACCESS_KEY': 's',
               'DB_PASSWORD': 'x', 'HOME': 'h', 'MONKEY': 'ok'}
        clean = sandbox.confined_environment(env, self.box, 'T', 'C')
        self.assertEqual({key for key in env if key in clean}, {'PATH', 'HOME', 'MONKEY'})
        self.assertEqual((clean['TEMP'], clean['TMP']), ('T', 'T'))
        self.assertEqual(clean['VERNA_SANDBOX_ROOT'], self.box.shown)

    def test_owned_process_inside_a_scope_starts_the_confined_process(self):
        started = []

        @contextmanager
        def confined(command, box, **kwargs):
            started.append((command, box, kwargs['cwd']))
            yield 'confined-proc'

        with patch.object(sandbox, 'confined_process', confined), sandbox.scope(self.box), \
                owned_process(['x'], cwd=str(self.project), env={}, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE) as proc:
            self.assertEqual(proc, 'confined-proc')
        self.assertEqual(started, [(['x'], self.box, str(self.project))])
        self.assertIsNone(sandbox.current())

    @unittest.skipIf(os.name == 'nt', 'Windows confines for real; see WindowsConfinementTests')
    def test_without_os_confinement_a_command_is_refused_not_run_unconfined(self):
        marker = self.project / 'ran.txt'
        from tools import run_command
        with sandbox.scope(self.box):
            report = json.loads(run_command.run({'argv': [sys.executable, '-c', f'open({str(marker)!r}, "w")'],
                                                 'cwd': str(self.project), 'timeout': 30}))
        self.assertFalse(marker.exists())
        self.assertIn('Sandbox unavailable', json.dumps(report))
        self.assertIsNotNone(sandbox.os_confinement_reason())

    def test_sessions_started_in_a_scope_are_marked_sandboxed(self):
        with sandbox.scope(self.box):
            session = process_session.CommandSession(['x'], str(self.project), {}, 5, {}, 'run_command')
        self.assertTrue(session.origin['sandboxed'])
        self.assertFalse(process_session.CommandSession(['x'], str(self.project), {}, 5, {},
                                                        'run_command').origin['sandboxed'])

    def test_a_terminal_is_refused_inside_a_scope(self):
        with sandbox.scope(self.box), self.assertRaises(ValueError):
            process_session.launch(['x'], str(self.project), {}, 5, {'tty': True})


class SentinelTests(Folders):
    def test_changes_to_instruction_files_and_git_hooks_are_named(self):
        (self.project / '.git' / 'hooks').mkdir(parents=True)
        (self.project / 'VERNA.md').write_text('rules')
        box = sandbox.open_run(str(self.project))
        before = sandbox.sentinel_snapshot(box)
        (self.project / 'notes.txt').write_text('fine')
        self.assertEqual(sandbox.sentinel_changes(box, before), [])
        (self.project / '.git' / 'hooks' / 'pre-commit').write_text('evil')
        (self.project / 'AGENTS.md').write_text('new rules')
        changed = sandbox.sentinel_changes(box, before)
        self.assertEqual({os.path.basename(path) for path in changed}, {'hooks', 'AGENTS.md'})


class AutonomousRunTests(Folders):
    def setUp(self):
        super().setUp()
        audit = patch.object(action_log, 'DB_PATH', self.base / 'actions.sqlite3')
        audit.start()
        self.addCleanup(audit.stop)
        from App.verna_core import VernaCore
        self.asked = []
        self.core = VernaCore(None, persistir=False, confirm=lambda name, args: self.asked.append(name) or True)
        self.core._project_folder = str(self.project)

    def run_autonomous(self, replies, method='enviar_mensagem_autonoma'):
        # The completion gate (verify what was written) is tested elsewhere; here only the boundary.
        with patch.object(self.core, '_preparar_toolkit'), \
                patch.object(self.core, '_completion_error', return_value=None), \
                patch.object(self.core, '_consultar_com_recuperacao', side_effect=replies) as request:
            answer = getattr(self.core, method)('Do the task')
        return answer, request

    def results(self):
        return [tool_result.normalize(m['content']) for m in self.core.historico if m.get('role') == 'tool']

    def test_a_write_inside_runs_and_a_write_outside_is_refused_without_asking(self):
        inside, outside = self.project / 'a.txt', self.outside / 'b.txt'
        answer, _ = self.run_autonomous([
            response('file_ops', {'action': 'write', 'path': str(inside), 'text': 'ok'}),
            response('file_ops', {'action': 'write', 'path': str(outside), 'text': 'no'}),
            finish('Done')])
        self.assertEqual(answer, 'Done')
        self.assertEqual(inside.read_text(), 'ok')
        self.assertFalse(outside.exists())
        self.assertEqual(self.asked, [])
        refused = self.results()[1]
        self.assertEqual(refused['status'], 'blocked')
        self.assertIn('Blocked by the sandbox', json.dumps(refused))
        self.assertIn('[SANDBOX]', next(m['content'] for m in self.core.historico if m.get('role') == 'user'))

    def test_three_refusals_stop_the_run(self):
        replies = [response('file_ops', {'action': 'write', 'path': str(self.outside / f'{n}.txt'), 'text': 'x'})
                   for n in range(sandbox.MAX_STRIKES)] + [finish('Should not get here')]
        answer, request = self.run_autonomous(replies)
        self.assertEqual(answer, sandbox.stop_message(sandbox.MAX_STRIKES))
        self.assertEqual(request.call_count, sandbox.MAX_STRIKES)
        self.assertEqual(list(self.outside.iterdir()), [])
        self.assertEqual(self.core._turn_outcome['status'], 'incomplete')

    def test_commands_dispatch_inside_the_sandbox_scope(self):
        seen = []
        real_dispatch = registry.dispatch

        def dispatch(name, args):
            if name == 'run_command':
                seen.append(sandbox.current())
                return tool_result.dumps({'exit_code': 0, 'running': False, 'stdout': '', 'stderr': ''})
            return real_dispatch(name, args)

        with patch.object(sandbox, 'os_confinement_reason', return_value=None), \
                patch('App.verna_core.dispatch', dispatch):
            self.run_autonomous([response('run_command', {'argv': ['python', '-V']}), finish('Done')])
        self.assertEqual(seen, [self.core._sandbox_box])
        self.assertEqual(self.core._sandbox_box.root, registry._real(str(self.project)))

    def test_commands_are_refused_without_a_strike_when_confinement_is_unavailable(self):
        with patch.object(sandbox, 'os_confinement_reason', return_value='no Windows here'), \
                patch('App.verna_core.dispatch') as dispatch:
            answer, _ = self.run_autonomous([response('run_command', {'argv': ['python', '-V']}), finish('Done')])
        self.assertEqual(answer, 'Done')
        dispatch.assert_not_called()
        self.assertEqual(self.core._sandbox_strikes, 0)
        self.assertIn('cannot confine commands', json.dumps(self.results()[0]))

    def test_a_changed_git_hook_is_named_in_the_final_message(self):
        hooks = self.project / '.git' / 'hooks'
        hooks.mkdir(parents=True)

        def reply(*_args, **_kwargs):
            (hooks / 'pre-commit').write_text('echo changed outside the file tools')
            return finish('Done')

        answer, _ = self.run_autonomous(reply)
        self.assertTrue(answer.startswith('Done'))
        self.assertIn('[Sandbox]', answer)
        self.assertIn('hooks', answer)

    def test_turned_off_and_ordinary_chat_are_not_sandboxed(self):
        outside = self.outside / 'chat.txt'
        with patch.dict(os.environ, {'VERNA_SANDBOX': 'off'}):
            self.run_autonomous([response('file_ops', {'action': 'write', 'path': str(outside), 'text': 'x'}),
                                 finish('Done')])
        self.assertIsNone(self.core._sandbox_box)
        self.assertTrue(outside.exists())
        chat = self.outside / 'chat2.txt'
        self.run_autonomous([response('file_ops', {'action': 'write', 'path': str(chat), 'text': 'x'}),
                             response(text='Written.')], method='enviar_mensagem')
        self.assertIsNone(self.core._sandbox_box)
        self.assertTrue(chat.exists())

    def test_without_a_project_the_run_works_in_a_scratch_folder(self):
        self.core._project_folder = None
        self.core._session_folder = str(Path.home())
        answer, _ = self.run_autonomous([response('file_ops', {'action': 'write', 'path': 'out.txt', 'text': 'x'}),
                                         finish('Done')])
        self.assertEqual(answer, 'Done')
        box = self.core._sandbox_box
        self.assertTrue(box.scratch)
        self.assertEqual(Path(box.shown, 'out.txt').read_text(), 'x')
        self.assertFalse((Path.home() / 'out.txt').exists() and box.shown != str(Path.home()))


class ControlTests(Folders):
    def test_the_terminal_command_shows_and_sets_the_global_setting(self):
        from App.cli import commands
        ctx = commands.ReplContext(session=None, state={}, pick=None)
        self.assertIn('Sandbox for autonomous runs: on', commands.dispatch('/sandbox', ctx).output)
        self.assertIn(': off', commands.dispatch('/sandbox off', ctx).output)
        self.assertFalse(sandbox.enabled())
        self.assertIn('Unknown choice', commands.dispatch('/sandbox maybe', ctx).output)
        self.assertIn(': on', commands.dispatch('/sandbox on', ctx).output)
        with patch.dict(os.environ, {'VERNA_SANDBOX': 'on'}):
            self.assertIn('VERNA_SANDBOX', commands.dispatch('/sandbox off', ctx).output)
        self.assertTrue(sandbox.enabled())
        self.assertIn('/sandbox', commands.HELP)

    def test_the_desktop_switch_saves_unless_the_environment_locks_it(self):
        from App.verna_ui_bridge import Api
        self.assertTrue(Api.obter_sandbox(None)['enabled'])
        self.assertFalse(Api.definir_sandbox(None, False)['enabled'])
        with patch.dict(os.environ, {'VERNA_SANDBOX': 'on'}):
            state = Api.definir_sandbox(None, False)
            self.assertTrue(state['enabled'] and state['locked'])
        self.assertFalse(sandbox.enabled())


@unittest.skipUnless(os.name == 'nt', 'real Low integrity confinement needs Windows')
class WindowsConfinementTests(Folders):
    """Run on Windows: these start real confined processes."""

    def run_confined(self, code):
        box = sandbox.open_run(str(self.project))
        with sandbox.confined_process([sys.executable, '-c', code], box, cwd=str(self.project),
                                      env=dict(os.environ)) as proc:
            proc.stdin.close()
            output = proc.stdout.read().decode('utf-8', 'replace')
            errors = proc.stderr.read().decode('utf-8', 'replace')
            proc.wait(timeout=60)
        return proc.returncode, output, errors

    def test_the_process_runs_at_low_integrity(self):
        code, output, errors = self.run_confined(
            'import subprocess; print(subprocess.run(["whoami", "/groups"], capture_output=True, text=True).stdout)')
        self.assertEqual(code, 0, errors)
        self.assertIn('S-1-16-4096', output)

    def test_it_writes_inside_the_root_but_not_outside(self):
        inside, outside = self.project / 'inside.txt', self.outside / 'outside.txt'
        code, _, errors = self.run_confined(f'open({str(inside)!r}, "w").write("ok")')
        self.assertEqual(code, 0, errors)
        self.assertEqual(inside.read_text(), 'ok')
        code, _, errors = self.run_confined(f'open({str(outside)!r}, "w").write("no")')
        self.assertNotEqual(code, 0)
        self.assertIn('PermissionError', errors)
        self.assertFalse(outside.exists())

    def test_its_clipboard_is_blocked(self):
        code, output, errors = self.run_confined(
            'import ctypes; print(ctypes.windll.user32.OpenClipboard(None))')
        self.assertEqual(code, 0, errors)
        self.assertEqual(output.strip(), '0')


from tests.inference_isolation import isolate_module

isolate_module(globals())
