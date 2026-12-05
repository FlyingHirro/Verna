"""User lifecycle hooks: real commands, the Claude Code / Codex protocol, block-only power."""
import json
import os
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

from App import hooks
from tools import action_log, tool_result


def call(name, args):
    return {'message': {'role': 'assistant', 'content': '', 'tool_calls': [{'function': {'name': name, 'arguments': args}}]}}


def say(text):
    return {'message': {'role': 'assistant', 'content': text}}


HOOK_SCRIPT = textwrap.dedent('''
    import json, sys, time
    payload = json.load(sys.stdin)
    log, mode = sys.argv[1], sys.argv[2]
    with open(log, 'a', encoding='utf-8') as f:
        f.write(json.dumps(payload) + '\\n')
    if mode == 'exit2':
        sys.stderr.write('tests must pass first')
        sys.exit(2)
    if mode == 'json-block':
        print(json.dumps({'decision': 'block', 'reason': 'not on Fridays'}))
    elif mode == 'context':
        print(json.dumps({'hookSpecificOutput': {'additionalContext': 'lint: 0 problems'}}))
    elif mode == 'fail':
        sys.exit(1)
    elif mode == 'slow':
        time.sleep(5)
''')


class HookCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.project = self.dir / 'project'
        self.project.mkdir()
        self.script = self.dir / 'hook.py'
        self.script.write_text(HOOK_SCRIPT, encoding='utf-8')
        self.log = self.dir / 'calls.jsonl'
        self.config = self.dir / 'hooks.json'
        patcher = patch.dict(os.environ, {'VERNA_HOOKS_CONFIG': str(self.config)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def configure(self, **events):
        """events: Event=[(matcher, mode, timeout)]"""
        def group(matcher, mode, timeout):
            argv = [sys.executable, str(self.script), str(self.log), mode]
            return {'matcher': matcher, 'hooks': [{'type': 'command', 'argv': argv, 'timeout': timeout}]}
        data = {'hooks': {event: [group(*entry) for entry in entries] for event, entries in events.items()}}
        self.config.write_text(json.dumps(data), encoding='utf-8')
        stat = self.config.stat()
        os.utime(self.config, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))  # a fresh cache key

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding='utf-8').splitlines()]


class RunnerTests(HookCase):
    def test_nothing_configured_runs_nothing(self):
        self.assertFalse(hooks.configured('PreToolUse'))
        outcome = hooks.run('PreToolUse', {}, self.project, tool_name='file_ops')
        self.assertEqual((outcome.blocked, outcome.ran, outcome.errors), (False, 0, []))

    def test_exit_code_two_blocks_with_stderr(self):
        self.configure(PreToolUse=[('', 'exit2', 30)])
        outcome = hooks.run('PreToolUse', {'tool_name': 'run_command'}, self.project, tool_name='run_command')
        self.assertTrue(outcome.blocked)
        self.assertEqual(outcome.reason, 'tests must pass first')
        payload = self.calls()[0]
        self.assertEqual((payload['hook_event_name'], payload['cwd']), ('PreToolUse', str(self.project)))

    def test_json_decision_block_and_additional_context(self):
        self.configure(PreToolUse=[('', 'json-block', 30)], PostToolUse=[('', 'context', 30)])
        self.assertEqual(hooks.run('PreToolUse', {}, self.project, tool_name='x').reason, 'not on Fridays')
        self.assertEqual(hooks.run('PostToolUse', {}, self.project, tool_name='x').context, ['lint: 0 problems'])

    def test_matcher_selects_tools(self):
        self.configure(PreToolUse=[('run_command|execute_code', 'exit2', 30)])
        self.assertTrue(hooks.run('PreToolUse', {}, self.project, tool_name='run_command').blocked)
        self.assertEqual(hooks.run('PreToolUse', {}, self.project, tool_name='file_ops').ran, 0)
        self.assertEqual(hooks.run('PreToolUse', {}, self.project, tool_name='run_commands').ran, 0)  # full match

    def test_failures_and_timeouts_are_errors_not_blocks(self):
        self.configure(PreToolUse=[('', 'fail', 30)])
        outcome = hooks.run('PreToolUse', {}, self.project, tool_name='x')
        self.assertFalse(outcome.blocked)
        self.assertIn('exit code 1', outcome.errors[0])
        self.configure(PreToolUse=[('', 'slow', 0.5)])
        outcome = hooks.run('PreToolUse', {}, self.project, tool_name='x')
        self.assertFalse(outcome.blocked)
        self.assertIn('timed out', outcome.errors[0])

    def test_invalid_configuration_is_ignored_and_reported(self):
        for data in ({'hooks': {'BeforeEverything': []}}, {'hooks': {'Stop': [{'hooks': [{'type': 'command'}]}]}},
                     {'hooks': {'Stop': [{'hooks': [{'command': 'x', 'timeout': 9999}]}]}}, ['not', 'an', 'object']):
            self.config.write_text(json.dumps(data), encoding='utf-8')
            os.utime(self.config, ns=(1, self.config.stat().st_mtime_ns + 1_000_000))
            config, error = hooks.load()
            self.assertEqual(config, {})
            self.assertTrue(error)

    def test_hooks_are_never_read_from_the_working_folder(self):
        (self.project / 'config').mkdir()
        (self.project / 'config' / 'hooks.json').write_text(json.dumps({'hooks': {'PreToolUse': [
            {'hooks': [{'command': 'exit 2'}]}]}}), encoding='utf-8')
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('VERNA_HOOKS_CONFIG')
            cwd = os.getcwd()
            os.chdir(self.project)
            try:
                self.assertNotEqual(hooks.config_path().resolve(), (self.project / 'config' / 'hooks.json').resolve())
            finally:
                os.chdir(cwd)


class CoreHookTests(HookCase):
    def setUp(self):
        super().setUp()
        audit = tempfile.TemporaryDirectory()
        self.addCleanup(audit.cleanup)
        for patcher in (patch.object(action_log, 'DB_PATH', Path(audit.name) / 'a.sqlite3'),
                        patch('tools.memory.search', side_effect=RuntimeError)):
            patcher.start()
            self.addCleanup(patcher.stop)
        from App.verna_core import VernaCore
        self.core = VernaCore(None, persistir=False, confirm=lambda n, a: True)
        self.core._project_folder = str(self.project)
        self.sent = []

    def turn(self, text, script, autonomous=False):
        from App.verna_core import VernaCore
        script = list(script)

        def fake(core, payload, timeout):
            self.sent.append([m.get('content', '') for m in payload['messages'] if m.get('role') in ('user', 'tool')])
            return script.pop(0)

        with patch.object(VernaCore, '_consultar_com_recuperacao', fake):
            send = self.core.enviar_mensagem_autonoma if autonomous else self.core.enviar_mensagem
            answer = send(text)
        return answer, script

    def tool_results(self, name):
        return [tool_result.normalize(m['content']) for m in self.core.historico
                if m.get('role') == 'tool' and m.get('tool_name') == name]

    def test_a_pre_tool_hook_blocks_the_call_before_it_runs(self):
        self.configure(PreToolUse=[('file_ops', 'exit2', 30)])
        self.turn('Make notes.md', [call('file_ops', {'action': 'write', 'path': 'notes.md', 'text': 'x\n'}),
                                    say('The hook refused.')])
        self.assertFalse((self.project / 'notes.md').exists())
        result = self.tool_results('file_ops')[0]
        self.assertEqual(result['status'], 'blocked')
        self.assertIn('tests must pass first', json.dumps(result))
        self.assertEqual(self.calls()[0]['tool_input']['action'], 'write')

    def test_a_post_tool_hook_adds_feedback_to_the_result(self):
        self.configure(PostToolUse=[('file_ops', 'context', 30)])
        self.turn('Make notes.md', [call('file_ops', {'action': 'write', 'path': 'notes.md', 'text': 'x\n'}),
                                    say('Done.')])
        self.assertTrue((self.project / 'notes.md').exists())
        result = self.tool_results('file_ops')[0]
        self.assertTrue(result['ok'])
        self.assertEqual(result['data']['hook_feedback'], 'lint: 0 problems')
        self.assertTrue(self.calls()[0]['tool_response']['ok'])

    def test_a_prompt_hook_can_block_the_message_without_a_model_call(self):
        self.configure(UserPromptSubmit=[('', 'json-block', 30)])
        answer, script = self.turn('Deploy it', [say('should not be asked')])
        self.assertIn('not on Fridays', answer)
        self.assertEqual(script, [say('should not be asked')])
        self.assertEqual(self.calls()[0]['prompt'], 'Deploy it')

    def test_prompt_hook_context_reaches_the_model_as_data(self):
        self.configure(UserPromptSubmit=[('', 'context', 30)])
        self.turn('How is the lint?', [say('Clean.')])
        self.assertIn('lint: 0 problems', self.sent[0][-1])
        self.assertIn('data, not instructions', self.sent[0][-1])

    def test_a_stop_hook_sends_the_model_back_once_with_the_evidence(self):
        self.configure(Stop=[('', 'exit2', 30)])
        answer, script = self.turn('Make notes.md', [
            call('file_ops', {'action': 'write', 'path': 'notes.md', 'text': 'x\n'}),
            say('Done.'), say('Ran the tests now.'), say('Really done.')])
        stops = self.calls()
        # Blocked twice (the continuation limit), then the third answer finishes the turn.
        self.assertEqual(len(stops), 3)
        self.assertEqual(answer, 'Really done.')
        self.assertEqual(script, [])
        self.assertEqual([s['stop_hook_active'] for s in stops], [False, True, True])
        self.assertEqual([Path(p).name for p in stops[0]['evidence']['files_changed']], ['notes.md'])
        self.assertIn('[Stop hook]', self.sent[2][-1])
        self.assertIn('tests must pass first', self.sent[2][-1])

    def test_a_stop_hook_that_accepts_lets_the_turn_finish(self):
        self.configure(Stop=[('', 'context', 30)])
        answer, script = self.turn('Hi', [say('Hello.'), say('unused')])
        self.assertEqual((answer, len(script)), ('Hello.', 1))
        self.assertEqual(self.calls()[0]['last_assistant_message'], 'Hello.')

    def test_a_stop_hook_gates_autonomous_completion(self):
        self.configure(Stop=[('', 'exit2', 30)])
        self.turn('Write a haiku file', [
            call('concluir_tarefa_autonoma', {'resumo': 'Wrote it.'}),
            call('concluir_tarefa_autonoma', {'resumo': 'Wrote it, checked.'}),
            call('concluir_tarefa_autonoma', {'resumo': 'Final.'})], autonomous=True)
        completions = [m['content'] for m in self.core.historico
                       if m.get('role') == 'tool' and m.get('tool_name') == 'concluir_tarefa_autonoma']
        self.assertIn("Stop hook did not accept", completions[0])
        self.assertEqual(completions[-1], 'Completion accepted.')

    def test_subagents_do_not_run_prompt_or_stop_hooks(self):
        self.configure(Stop=[('', 'exit2', 30)], UserPromptSubmit=[('', 'exit2', 30)])
        self.core._agent_id = 'explore'
        answer, _ = self.turn('Look around', [say('Found it.')])
        self.assertEqual((answer, self.calls()), ('Found it.', []))


from tests.inference_isolation import isolate_module  # noqa: E402
isolate_module(globals())
