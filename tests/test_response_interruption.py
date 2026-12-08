"""Interruption keeps the visible answer and a valid tool conversation."""
import unittest
from unittest.mock import patch

from tools.llamacpp_backend.provider_client import ResponseView as ChatResponse
from App.verna_core import VernaCore
from tools import execution_control as execution, tool_result


class InterruptionTests(unittest.TestCase):
    def test_cancel_midstream_persists_partial_and_next_turn_receives_it(self):
        core = VernaCore(123, persistir=True)
        def chunks():
            yield ChatResponse(model='test', message={'role': 'assistant', 'content': 'Already received'})
            core.cancelar_modo_autonomo()
            execution.check()
        def respond(*args, **kwargs):
            return core._acumular_stream(chunks(), {'role': 'assistant', 'content': ''}, {}, {'thinking_chars': 0})
        with patch.object(core, '_preparar_toolkit'), patch('App.verna_core.conversation_store.adicionar_mensagem') as save:
            with patch.object(core, '_consultar_com_recuperacao', side_effect=respond):
                answer = core.enviar_mensagem('Explain')
            self.assertIn('Already received', answer)
            self.assertIn('Answer stopped', answer)
            self.assertEqual(core.historico[-1]['content'], answer)
            self.assertEqual(save.call_args.args, (123, 'assistant', answer))
            def resume(payload, timeout):
                self.assertTrue(any(m.get('content') == answer for m in payload['messages']))
                return {'message': {'role': 'assistant', 'content': 'Continued'}}
            with patch.object(core, '_consultar_com_recuperacao', side_effect=resume):
                self.assertEqual(core.enviar_mensagem('Continue'), 'Continued')
            self.assertEqual(core._interrupted_text, '')

    def test_partial_json_calls_are_never_saved_or_dispatched(self):
        core = VernaCore(None, persistir=False)
        core._json_tool_mode = True
        def chunks():
            yield ChatResponse(model='test', message={'role': 'assistant', 'content': '{"response":"Visible","tool_calls":[{"function":{"name":"delete_file"'})
            core.cancelar_modo_autonomo()
            execution.check()
        with patch.object(core, '_preparar_toolkit'), patch('App.verna_core.dispatch') as dispatch:
            with patch.object(core, '_consultar_com_recuperacao', side_effect=lambda *a, **kw: core._acumular_stream(
                    chunks(), {'role': 'assistant', 'content': ''}, {}, {'thinking_chars': 0})):
                answer = core.enviar_mensagem('Explain')
        self.assertIn('Visible', answer)
        self.assertNotIn('delete_file', answer)
        self.assertNotIn('tool_calls', core.historico[-1])
        dispatch.assert_not_called()

    def test_cancellation_fills_remaining_batch_results_without_replay(self):
        core = VernaCore(None, persistir=False)
        def first(*args):
            core.cancelar_modo_autonomo()
            return tool_result.dumps('Completed once')
        control = execution.ExecutionControl(core._cancelar_autonomo)
        with execution.scope(control), patch.object(core, '_run_recorded_tool', side_effect=first) as run:
            core._executar_chamadas([('first', {}), ('second', {}), ('third', {})])
        self.assertEqual(run.call_count, 1)
        results = core.historico[-3:]
        self.assertEqual([m['tool_name'] for m in results], ['first', 'second', 'third'])
        self.assertEqual(tool_result.normalize(results[1]['content'])['status'], 'cancelled')

    def test_calls_and_text_in_final_chunk_are_processed(self):
        core = VernaCore(None, persistir=False)
        chunk = ChatResponse(model='test', done=True, done_reason='stop', prompt_eval_count=10, eval_count=5,
            message={'role': 'assistant', 'content': 'Final', 'tool_calls': [
                {'function': {'name': 'read_file', 'arguments': {'path': 'example'}}}]})
        body = core._acumular_stream(iter([chunk]), {'role': 'assistant', 'content': ''}, {}, {'thinking_chars': 0})
        self.assertEqual(body['message']['content'], 'Final')
        self.assertEqual(len(body['message']['tool_calls']), 1)
        self.assertEqual(body['prompt_eval_count'] + body['eval_count'], 15)

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
