"""Fixes from the second scan of real sessions: things that stalled or slowed long runs, or fed
the model wrong or noisy information. One small test per behaviour."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from App.context_compaction import extractive, source
from App.task_checkpoint import is_resume_request
from App.verna_core import VernaCore
from tools import file_ops, tool_result
from tools.registry import TOOLS
from tools.tool_input_repair import repair


def fix(name, args):
    return repair(name, args, TOOLS)


class ResumeWording(unittest.TestCase):
    def test_the_words_the_stop_message_suggests_resume_the_saved_task(self):
        for text in ('keep going', 'Keep working', 'go on', 'carry on', 'continue'):
            self.assertTrue(is_resume_request(text), text)
        for text in ('keep it short', 'going on a trip', 'carry the one'):
            self.assertFalse(is_resume_request(text), text)


class BlockedCalls(unittest.TestCase):
    def setUp(self):
        self.core = VernaCore(None, persistir=False)

    def test_a_timeout_of_a_read_only_tool_does_not_block_it(self):
        fingerprint = self.core._call_fingerprint('run_tests', {})
        self.core._record_tool_outcome('run_tests', {}, tool_result.dumps('slow', 'timeout'), None, False)
        self.assertFalse(self.core._failed_attempts[fingerprint]['uncertain'])

    def test_the_block_says_why_and_what_to_do(self):
        uncertain = self.core._blocked_repeat_reason('run_command', {'command': 'make'},
                                                     {'status': 'timeout', 'uncertain': True})
        self.assertIn('effects are unknown', uncertain)
        self.assertIn('longer timeout', uncertain)
        declined = self.core._blocked_repeat_reason('run_command', {}, {'status': 'declined'})
        self.assertIn('declined', declined)

    def test_a_new_error_is_progress_and_a_blocked_repeat_is_not(self):
        feitas = set()
        self.core._ultimos_resultados = [tool_result.normalize(tool_result.dumps('test failed: x', 'error'))]
        self.assertTrue(self.core._rodada_progrediu([('run_tests', {})], feitas))
        self.assertFalse(self.core._rodada_progrediu([('run_tests', {})], feitas))  # Same error again.
        self.core._ultimos_resultados = [tool_result.normalize(tool_result.dumps('Not run', 'blocked'))]
        self.assertFalse(self.core._rodada_progrediu([('run_tests', {'x': 1})], feitas))

    def test_a_completion_result_goes_before_runtime_notes_of_its_round(self):
        self.core.historico += [{'role': 'assistant', 'tool_calls': [{'id': 'a'}, {'id': 'b'}]},
                                {'role': 'tool', 'tool_call_id': 'a', 'content': 'x'},
                                {'role': 'user', 'content': '[Runtime recovery check] ...'}]
        self.core._append_tool_result({'role': 'tool', 'tool_call_id': 'b', 'content': 'y'})
        self.assertEqual([m['role'] for m in self.core.historico[-4:]], ['assistant', 'tool', 'tool', 'user'])


class Compaction(unittest.TestCase):
    def test_runtime_notes_are_not_user_requests_and_handoffs_do_not_nest(self):
        messages = [{'role': 'user', 'content': 'Build the parser'},
                    {'role': 'user', 'content': 'Continue the task by calling tools.', '_runtime_note': True},
                    {'role': 'user', 'content': '[Runtime recovery check] ...'},
                    {'role': 'user', 'content': 'saved', '_task_checkpoint': True}]
        handoff = extractive(source(messages))
        for _ in range(5):
            handoff = extractive(source([{'role': 'user', 'content': 'and add tests'}], handoff))
        value = json.loads(handoff)
        self.assertEqual(value['original_request'], 'Build the parser')
        self.assertNotIn('Continue the task', handoff)
        self.assertNotIn('\\\\', handoff)  # No re-escaped JSON inside JSON.

    def test_a_large_window_frees_half_its_history_budget(self):
        from App import core_context_budget
        self.assertGreater(core_context_budget.PRUNE_HEADROOM_LARGE, core_context_budget.PRUNE_HEADROOM)

    def summarize(self, think, chunks):
        core = VernaCore(None, persistir=False)
        core._last_wire = {'messages': [{'role': 'user', 'content': 'x'}], 'think': think}
        sent = []

        class Stream:
            def __init__(self, payload):
                sent.append(payload)

            def __enter__(self):
                return iter(chunks)

            def __exit__(self, *exc):
                return False

        from tools import execution_control as execution
        with execution.scope(execution.ExecutionControl()), \
                patch.object(core._runtime_harness, 'stream', side_effect=lambda f, payload, *a: Stream(payload)), \
                patch('builtins.print'):
            return core, core._summarize_context([{'role': 'user', 'content': 'x'}]), sent

    def test_summaries_keep_a_high_thinking_level_so_the_prompt_cache_holds(self):
        done = {'message': {'content': 'GOAL: parse\nDONE: lexer'}, 'done': True, 'done_reason': 'stop'}
        _, _, sent = self.summarize('xhigh', [done])
        self.assertEqual(sent[0]['think'], 'xhigh')
        self.assertEqual(sent[0]['options']['thinking_budget'], 800)
        _, _, sent = self.summarize('medium', [done])
        self.assertIs(sent[0]['think'], False)  # Same prefix with thinking off at the default effort.

    def test_a_summary_written_in_the_thinking_is_used_and_success_resets_the_attempts(self):
        chunks = [{'message': {'thinking': 'Let me see. GOAL: parse\nDONE: lexer'}},
                  {'message': {'content': ''}, 'done': True, 'done_reason': 'stop'}]
        core, summary, _ = self.summarize('xhigh', chunks)
        self.assertEqual(json.loads(summary)['method'], 'model')
        self.assertEqual(core._summary_attempts, 0)


class ToolSurface(unittest.TestCase):
    def test_process_session_and_task_tools_are_preloaded(self):
        from tools.tool_catalog import WORKSPACE_TOOLS
        self.assertTrue({'process_session', 'task_checkpoint', 'task_progress'} <= WORKSPACE_TOOLS)

    def test_polls_may_wait_two_minutes(self):
        from tools import process_session
        self.assertEqual(process_session.POLL_MAX_MS, 120000)
        self.assertEqual(process_session.number({'yield_time_ms': 90000}, 'yield_time_ms', 1000, 0,
                                                process_session.POLL_MAX_MS, integer=True), 90000)

    def test_a_pipe_that_hides_a_failure_gets_a_warning(self):
        from tools.process_session import pipe_warning
        report = {'running': False, 'exit_code': 0, 'stdout': 'error[E0308]: mismatched types\n', 'stderr': ''}
        self.assertIn('pipefail', pipe_warning('cargo clippy 2>&1 | tail -5', report)['warning'])
        self.assertNotIn('warning', pipe_warning('cargo clippy || true', report))
        self.assertNotIn('warning', pipe_warning('ls | head', dict(report, stdout='a\nb\n')))

    def test_the_failure_summary_names_the_error_line(self):
        message = tool_result.failure_message({'exit_code': 101, 'stdout': 'test a ... FAILED\nerror: test failed',
                                               'stderr': 'Finished `dev` profile'}, 'error')
        self.assertEqual(message, 'exit code 101: error: test failed')

    def test_validation_errors_do_not_echo_a_huge_value(self):
        from tools.tool_protocol import validate_arguments
        with self.assertRaises(ValueError) as caught:
            validate_arguments({'files': '[1] x' * 10000}, {'type': 'object', 'properties': {'files': {'type': 'array'}}})
        self.assertLess(len(str(caught.exception)), 300)
        self.assertIn('not valid JSON', str(caught.exception))

    def test_the_model_copy_drops_hashes_and_default_flags(self):
        result = tool_result.dumps({'path': 'a.py', 'revision': 'r1', 'sha256': 'f' * 64, 'before_sha256': 'e' * 64,
                                    'dry_run': False, 'diff': '-a\n+b'})
        slim = tool_result.payload(tool_result.for_model(result))
        self.assertEqual(slim, {'path': 'a.py', 'revision': 'r1', 'diff': '-a\n+b'})

    def test_checkpoint_results_leave_out_bookkeeping(self):
        view = VernaCore._checkpoint_view({'task_id': 't', 'plan': None, 'actions': [{}] * 40,
                                           'failed_attempts': {'f' * 64: {}}, 'verification': {'x': 1}})
        self.assertEqual(view, {'task_id': 't', 'plan': None, 'recent_actions': 40})


class Repairs(unittest.TestCase):
    def test_argv_text_that_swallowed_the_other_arguments(self):
        result = fix('run_command', {'argv': ['["./wren", "run"], "cwd": "/tmp", "timeout": 40}']})
        self.assertEqual(result.args, {'argv': ['./wren', 'run'], 'cwd': '/tmp', 'timeout': 40})
        self.assertEqual(fix('run_command', {'argv': ['["bash", "-c", "ls"],']}).args['argv'], ['bash', '-c', 'ls'])

    def test_read_arguments_without_action_are_a_read(self):
        self.assertEqual(fix('file_ops', {'path': 'a.py', 'numbered': True}).args['action'], 'read')
        self.assertNotIn('action', fix('file_ops', {'path': 'a.py', 'text': 'x'}).args)

    def test_arguments_wrapped_in_arguments_are_unwrapped(self):
        self.assertEqual(fix('run_command', {'arguments': {'command': 'ls'}, 'cwd': '/tmp'}).args,
                         {'command': 'ls', 'cwd': '/tmp'})

    def test_a_revision_inside_edits_without_paths_moves_to_the_top(self):
        result = fix('file_ops', {'action': 'edit', 'path': 'a.py', 'edits': [
            {'find': 'x', 'replacement': 'y', 'expected_revision': 'r0123456789'}]})
        self.assertEqual(result.args['expected_revision'], 'r0123456789')
        self.assertEqual(result.args['edits'], [{'find': 'x', 'replacement': 'y'}])


class FileEdits(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'lib.rs'

    def call(self, **args):
        return json.loads(file_ops.run({'path': str(self.path), **args}))

    def test_a_formatter_change_returns_a_fresh_revision_to_retry_with(self):
        self.path.write_text('fn a() {}\nfn b() {}\n')
        token = self.call(action='read')['revision']
        self.path.write_text('fn a() {}\n\nfn b() {}\n')  # cargo fmt
        conflict = self.call(action='edit', find='fn b() {}', replacement='fn b() { 1 }', expected_revision=token)
        self.assertEqual(conflict['status'], 'conflict')
        fresh = conflict['revision']
        self.call(action='edit', find='fn b() {}', replacement='fn b() { 1 }', expected_revision=fresh)
        self.assertIn('fn b() { 1 }', self.path.read_text())

    def test_a_write_with_no_text_says_nothing_was_written(self):
        core = VernaCore(None, persistir=False)
        _, refusal = core._keep_or_apply_refused_write({'action': 'write', 'path': str(self.path), 'overwrite': True})
        self.assertIn('nothing was written', tool_result.normalize(refusal)['error']['message'])


class CrossChatNoise(unittest.TestCase):
    def test_filler_words_match_nothing(self):
        from tools.conversation_store import _termos
        self.assertEqual(_termos('great. Thanks, Verna'), set())
        self.assertEqual(_termos('keep going'), set())


class WorkingHistory(unittest.TestCase):
    def test_history_is_saved_during_a_long_turn(self):
        core = VernaCore(None, persistir=False)
        core._working_history_saved_at = time.monotonic() - core.WORKING_HISTORY_EVERY - 1
        with patch.object(core, '_save_working_history') as save:
            core._save_working_history_periodically()
            core._save_working_history_periodically()
        self.assertEqual(save.call_count, 1)


class TerminalSurfaces(unittest.TestCase):
    def test_durations_past_an_hour_read_in_hours(self):
        from App.tui.cost import duration
        self.assertEqual(duration(11520), '3h 12m')
        self.assertEqual(duration(125), '2m 05s')

    def test_an_interrupted_conversation_says_so_on_the_home_screen(self):
        from App.tui.screens import recent_rows
        rows = recent_rows([{'id': 1, 'titulo': 'Parser', 'task_status': 'interrupted', 'mensagens': 4}])
        self.assertIn('interrupted', rows[0][2])

    def test_the_hint_line_shows_how_long_a_turn_has_run(self):
        from App.tui.bars import HintLine
        line = HintLine()
        line.mode, line.state, line.activity = 'auto', 'working', 'working 3h 12m'
        self.assertIn('working 3h 12m', line._parts()[1])
        line.state = 'idle'
        self.assertNotIn('working 3h', line._parts()[1])

    def test_strata_refusals_reach_the_terminal_in_english_and_others_keep_their_reason(self):
        from App.local_host import _english_error
        self.assertIn('Strata is already running', _english_error('O Strata já está rodando Gyro.', 'Could not.'))
        self.assertEqual(_english_error('Falha X', 'Could not change the model.'),
                         'Could not change the model. Falha X')


from tests.inference_isolation import isolate_module  # noqa: E402
isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
