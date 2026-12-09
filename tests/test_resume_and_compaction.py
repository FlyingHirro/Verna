"""H5 (resume keeps the working history) and H6 (compaction reuses the cached conversation)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import action_log, conversation_store, tool_result, workspace_store


def call(name, args):
    return {'message': {'role': 'assistant', 'content': '', 'tool_calls': [{'function': {'name': name, 'arguments': args}}]}}


def say(text):
    return {'message': {'role': 'assistant', 'content': text}}


class Isolated(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for module, name in ((conversation_store, 'chats.db'), (workspace_store, 'workspace.db'),
                             (action_log, 'actions.db')):
            patcher = patch.object(module, 'DB_PATH', self.root / name if module is not conversation_store
                                   else str(self.root / name))
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch('tools.memory.search', side_effect=RuntimeError)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.project = self.root / 'project'
        self.project.mkdir()

    def core(self, cid):
        from App.verna_core import VernaCore
        core = VernaCore(cid, persistir=True, confirm=lambda n, a: True,
                         mensagens_iniciais=conversation_store.obter_mensagens(cid, limite=200))
        core._session_folder = str(self.project)  # a terminal session folder (persistent cores reset projects)
        return core

    def turn(self, core, text, script):
        from App.verna_core import VernaCore
        script = list(script)
        with patch.object(VernaCore, '_consultar_com_recuperacao', lambda c, p, timeout: script.pop(0)):
            return core.enviar_mensagem(text)


class ResumeKeepsTheWorkingHistory(Isolated):
    def test_the_store_round_trips_a_working_history(self):
        cid = conversation_store.criar_conversa('t')
        messages = [{'role': 'user', 'content': 'hi'}, {'role': 'tool', 'tool_name': 'x', 'content': 'r'}]
        conversation_store.save_working_history(cid, messages, 1)
        self.assertEqual(conversation_store.load_working_history(cid), (messages, 1))

    def test_a_reopened_conversation_remembers_what_it_read(self):
        (self.project / 'notes.txt').write_text('SECRET-PLAN-42', encoding='utf-8')
        cid = conversation_store.criar_conversa('t')
        first = self.core(cid)
        self.turn(first, 'Read notes.txt', [call('file_ops', {'action': 'read', 'path': 'notes.txt'}), say('Read it.')])
        reopened = self.core(cid)  # a restart: a new core for the same conversation
        tools = [m for m in reopened.historico if m.get('role') == 'tool']
        self.assertTrue(any('SECRET-PLAN-42' in m['content'] for m in tools))
        self.assertEqual(sum(m.get('role') == 'system' for m in reopened.historico), 1)

    def test_a_changed_transcript_falls_back_to_the_text_history(self):
        cid = conversation_store.criar_conversa('t')
        first = self.core(cid)
        self.turn(first, 'Read notes', [call('file_ops', {'action': 'list', 'path': '.'}), say('Listed.')])
        conversation_store.adicionar_mensagem(cid, 'user', 'a message from another client')
        reopened = self.core(cid)
        self.assertFalse(any(m.get('role') == 'tool' for m in reopened.historico))
        self.assertEqual(reopened.historico[-1]['content'], 'a message from another client')

    def test_huge_tool_outputs_are_compacted_when_saved(self):
        (self.project / 'big.txt').write_text('x' * 30000, encoding='utf-8')
        cid = conversation_store.criar_conversa('t')
        first = self.core(cid)
        self.turn(first, 'Read big', [call('file_ops', {'action': 'read', 'path': 'big.txt', 'max_chars': 30000}),
                                      say('Big.')])
        saved, _ = conversation_store.load_working_history(cid)
        self.assertTrue(all(len(m.get('content') or '') <= 9000 for m in saved if m.get('role') == 'tool'))


class CompactionReusesTheCache(Isolated):
    def test_the_summary_request_is_the_last_request_plus_one_instruction(self):
        from App.verna_core import VernaCore
        from tools import execution_control as execution
        core = VernaCore(None, persistir=False)
        core._last_wire = {'messages': [{'role': 'system', 'content': 'S'}, {'role': 'user', 'content': 'old work'},
                                        {'role': 'assistant', 'content': 'did it'}],
                           'tools': [{'type': 'function', 'function': {'name': 'file_ops'}}], 'think': 'medium'}
        captured = {}

        class Stream:
            def __enter__(self_inner):
                return iter([{'message': {'content': 'GOAL: x\nDECISIONS: y\nOPEN: z'}, 'done': True,
                              'done_reason': 'stop'}])

            def __exit__(self_inner, *args):
                return False

        def stream(factory, payload, timeout, *args):
            captured.update(payload=payload, timeout=timeout)
            return Stream()

        with patch.object(core._runtime_harness, 'stream', side_effect=stream), \
                execution.scope(execution.ExecutionControl(timeout=300)):
            summary = core._summarize_context([{'role': 'user', 'content': 'old work'}])
        payload = captured['payload']
        self.assertEqual(payload['messages'][:3], core._last_wire['messages'])
        self.assertEqual(payload['messages'][-1]['role'], 'user')
        self.assertIn('Summarize', payload['messages'][-1]['content'])
        self.assertEqual(payload['tools'], core._last_wire['tools'])
        # Thinking off: at the turn's level the model spent the budget thinking and wrote no summary.
        self.assertIs(payload['think'], False)
        self.assertGreaterEqual(captured['timeout'], 90)
        self.assertIn('DECISIONS: y', json.loads(summary)['handoff'])


from tests.inference_isolation import isolate_module  # noqa: E402
isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
