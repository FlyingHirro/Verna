"""Thinking stays native, separate, and controlled by the user's selection."""
import copy
import json
import unittest
from unittest.mock import patch

import httpx

from App.verna_core import VernaCore
from tools.llamacpp_backend.provider_client import LlamaCppClient, GEMMA_THINKING_INSTRUCTION

RUNTIME = {'aliases': ['fixture'], 'server_alias': 'fixture', 'context': 32768,
           'draft_tokens': 0, 'thinking_default': True, 'family': 'gemma4'}


class LlamaCppThinkingTests(unittest.TestCase):
    def test_enabled_thinking_disambiguates_direct_answers_without_mutating_history(self):
        messages = [{'role': 'system', 'content': 'Answer ordinary questions directly.'},
                    {'role': 'user', 'content': '17 times 23?'}]
        original = copy.deepcopy(messages)
        with LlamaCppClient('http://127.0.0.1', RUNTIME) as client:
            on = client.build_request('fixture', messages, think=True)
            off = client.build_request('fixture', messages, think=False)
        self.assertEqual(messages, original)
        self.assertTrue(on['messages'][0]['content'].startswith(GEMMA_THINKING_INSTRUCTION))
        self.assertEqual(off['messages'], original)
        self.assertTrue(on['chat_template_kwargs']['enable_thinking'])
        self.assertFalse(off['chat_template_kwargs']['enable_thinking'])
        self.assertEqual(on['reasoning_format'], 'deepseek')

    def test_other_families_keep_their_own_native_thinking_contract(self):
        with LlamaCppClient('http://127.0.0.1', {**RUNTIME, 'family': 'qwen35'}) as client:
            body = client.build_request('fixture', [{'role': 'user', 'content': 'Hi'}], think=True)
        self.assertEqual(len(body['messages']), 1)
        self.assertTrue(body['chat_template_kwargs']['enable_thinking'])

    def test_native_sse_reaches_core_thought_callback_without_leaking_into_answer(self):
        thoughts, text, requests = [], [], []
        events = [
            {'choices': [{'delta': {'reasoning_content': 'Checking the multiplication. '}}]},
            {'choices': [{'delta': {'reasoning_content': 'The result is 391.'}}]},
            {'choices': [{'delta': {'content': '391'}, 'finish_reason': 'stop'}]},
            {'choices': [], 'usage': {'prompt_tokens': 4400, 'completion_tokens': 30}}]

        def handler(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, text=''.join('data: ' + json.dumps(e) + '\n\n' for e in events) + 'data: [DONE]\n\n')

        def factory(**kwargs):
            return LlamaCppClient('http://127.0.0.1', RUNTIME, transport=httpx.MockTransport(handler))

        core = VernaCore(None, persistir=False, on_pensamento=thoughts.append, on_texto=text.append)
        with patch('App.verna_core.ollama_client', side_effect=factory):
            result = core._consultar_modelo_streaming({'model': 'fixture', 'messages': core.historico,
                'think': True, 'options': {'num_ctx': 32768}}, timeout=5)
        self.assertEqual(''.join(thoughts), 'Checking the multiplication. The result is 391.')
        self.assertEqual(result['message']['content'], '391')
        self.assertEqual(''.join(e['text'] for e in text if e['kind'] == 'delta'), '391')
        self.assertEqual(next(e['used'] for e in text if e['kind'] == 'context'), 4430)
        self.assertTrue(requests[0]['messages'][0]['content'].startswith(GEMMA_THINKING_INSTRUCTION))


if __name__ == '__main__':
    unittest.main()
