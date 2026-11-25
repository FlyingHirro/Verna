"""Across a multi-turn session every request extends the previous one.

llama.cpp reuses only the common prefix of consecutive requests, and models
with sliding-window memory cannot rewind at all, so any change in the middle of
the prompt re-reads everything after it. Plan updates, @tool notes, paused-task
notices and other per-turn data must never break the prefix; only loading a new
tool schema (rendered before the conversation) may.
"""
import unittest

from experiments.prompt_reuse_bench import simulate
from App.verna_core import VernaCore


class PromptReuseTests(unittest.TestCase):
    def test_scripted_session_only_rereads_when_a_tool_schema_loads(self):
        rows = simulate()
        self.assertGreater(len(rows), 10)
        broken = [row for row in rows[1:] if row['avoidable'] and not row['tools_changed']]
        self.assertEqual(broken, [], 'requests re-read old prompt text: %r' % broken)

    def test_settled_blocks_keep_their_rendered_place_and_are_not_resent(self):
        core = VernaCore(None, persistir=False)
        first = {'role': 'user', 'content': 'first request'}
        core.historico.append(first)
        core._mensagem_tarefa = first
        notice = {'role': 'user', '_task_checkpoint': True, 'content': '[Saved unfinished task available] x'}
        core.historico.insert(1, notice)
        core._turn_data_snapshot = [dict(notice)]
        core._settle_turn_data()
        # Same content, now an ordinary message right before the request it preceded.
        index = core.historico.index(first)
        self.assertEqual(core.historico[index - 1]['content'], notice['content'])
        self.assertFalse(core.historico[index - 1].get('_task_checkpoint'))
        # The same block is not sent again by the next turn.
        second = {'role': 'user', 'content': 'second request'}
        core.historico.extend([{'role': 'assistant', 'content': 'ok'}, second])
        core._mensagem_tarefa = second
        core.historico.insert(1, dict(notice))
        core._podar_historico()
        self.assertEqual(sum(m['content'] == notice['content'] for m in core.historico), 1)


from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
