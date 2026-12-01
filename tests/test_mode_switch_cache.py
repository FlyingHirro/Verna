"""H14: switching Chat <-> Auto must not rewrite the cached prompt prefix."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import action_log


class ModeSwitchKeepsThePrefix(unittest.TestCase):
    def capture(self, method, text):
        from App.verna_core import VernaCore
        from App.harness import merge_system_messages
        from App.prompt_context import messages_for_request
        payloads = []
        reply = {'message': {'role': 'assistant', 'content': '', 'tool_calls': [{'function': {
            'name': 'concluir_tarefa_autonoma', 'arguments': {'resumo': 'done', 'status': 'completed'}}}]}}

        def fake(self, payload, timeout):
            wire = merge_system_messages(messages_for_request(payload['messages'], self._mensagem_tarefa))
            payloads.append((wire, payload['tools']))
            return reply

        with tempfile.TemporaryDirectory() as audit, patch.object(action_log, 'DB_PATH', Path(audit) / 'a.sqlite3'), \
                patch.object(VernaCore, '_consultar_com_recuperacao', fake), \
                patch('tools.memory.search', side_effect=RuntimeError):
            core = VernaCore(None, persistir=False)
            answer = getattr(core, method)(text)
        return payloads[0], answer

    def test_system_prompt_and_tools_are_identical_in_both_modes(self):
        (chat_wire, chat_tools), _ = self.capture('enviar_mensagem', 'list the files')
        (auto_wire, auto_tools), _ = self.capture('enviar_mensagem_autonoma', 'list the files')
        self.assertEqual(chat_wire[0], auto_wire[0])
        self.assertEqual(json.dumps(chat_tools, sort_keys=True), json.dumps(auto_tools, sort_keys=True))

    def test_a_completion_call_in_chat_ends_the_turn_with_its_summary(self):
        _, answer = self.capture('enviar_mensagem', 'list the files')
        self.assertEqual(answer, 'done')


from tests.inference_isolation import isolate_module  # noqa: E402
isolate_module(globals())

if __name__ == '__main__':
    unittest.main()
