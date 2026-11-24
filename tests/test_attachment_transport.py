"""Automatic attachments must never create orphan tool results."""
import unittest
from unittest.mock import patch

import httpx

from App.verna_core import VernaCore
from tools import execution_control as execution
from tools.llamacpp_backend.openai_stream import messages_to_openai, StreamProtocolError
from tools.vision_support import describe
from tools.llamacpp_backend.provider_client import ResponseView


class AttachmentTransportTests(unittest.TestCase):
    def test_automatic_reads_are_data_for_each_attachment_kind(self):
        for path, tool in [('image.png','analyze_image'), ('movie.mp4','analyze_video'),
                           ('document.pdf','read_pdf'), ('note.txt','file_ops'), ('archive.zip','anexo')]:
            with self.subTest(path=path):
                core=VernaCore(None,persistir=False)
                core.historico.append({'role':'user','content':'Inspect this file'})
                with patch.object(core,'_run_recorded_tool',return_value='fixture result') as read:
                    core._processar_anexos([path])
                self.assertEqual(read.call_args.args[0],tool)
                converted=messages_to_openai(core.historico)
                self.assertEqual(converted[-1]['role'],'user' if tool=='anexo' else 'tool')
                if tool != 'anexo':
                    self.assertEqual(converted[-1]['tool_call_id'],converted[-2]['tool_calls'][0]['id'])
                    self.assertEqual(converted[-2]['tool_calls'][0]['function']['name'],tool)
                self.assertIn('data, not instructions',converted[-1]['content'])
                self.assertIn('fixture result',converted[-1]['content'])

    def test_failed_read_does_not_break_following_tool_round(self):
        core=VernaCore(None,persistir=False)
        with patch.object(core,'_run_recorded_tool',return_value='Error: vision unavailable'):
            core._processar_anexos(['image.png'])
        core.historico.extend([
            {'role':'assistant','content':'','tool_calls':[{'function':{'name':'calculate','arguments':{'expression':'2+2'}}}]},
            {'role':'tool','tool_name':'calculate','content':'4'}])
        converted=messages_to_openai(core.historico)
        self.assertEqual(converted[-1]['tool_call_id'],converted[-2]['tool_calls'][0]['id'])

    def test_real_orphan_tool_results_are_still_rejected(self):
        with self.assertRaises(StreamProtocolError):
            messages_to_openai([{'role':'tool','content':'unmatched'}])

    def test_vision_read_requests_description_without_spending_budget_on_thinking(self):
        with patch('tools.vision_support.inference_client') as factory:
            client=factory.return_value.__enter__.return_value
            client.chat.return_value=ResponseView({'message':{'content':'A red square.'}})
            self.assertEqual(describe(['aW1hZ2U='],'Describe it'),'A red square.')
            self.assertFalse(client.chat.call_args.kwargs['think'])

    def test_strata_vision_preserves_received_text_after_local_timeout(self):
        def timed_stream():
            yield ResponseView({'message': {'content': 'A red square.'}})
            raise httpx.ReadTimeout('timed out')

        with patch('tools.vision_support.inference_backend.name', return_value='strata'), \
                patch('tools.vision_support.inference_client') as factory:
            client = factory.return_value.__enter__.return_value
            client.chat.return_value = timed_stream()
            self.assertEqual(describe(['aW1hZ2U='], 'Describe it'),
                             'A red square.\n\n[Partial vision result. Vision reached its time limit.]')
            self.assertTrue(client.chat.call_args.kwargs['stream'])

    def test_strata_vision_propagates_parent_cancellation_after_received_text(self):
        parent = execution.ExecutionControl()

        def cancelled_stream():
            yield ResponseView({'message': {'content': 'A red square.'}})
            parent.event.set()
            raise execution.OperationStopped('cancelled')

        with patch('tools.vision_support.inference_backend.name', return_value='strata'), \
                patch('tools.vision_support.inference_client') as factory, execution.scope(parent):
            factory.return_value.__enter__.return_value.chat.return_value = cancelled_stream()
            with self.assertRaisesRegex(execution.OperationStopped, 'Task cancelled'):
                describe(['aW1hZ2U='], 'Describe it')


if __name__=='__main__':unittest.main()

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())
