"""Thinking stays native, separate, and controlled by the user's selection."""
import copy
import json
import unittest
from unittest.mock import patch

import httpx

from App.verna_core import VernaCore
from tools.llamacpp_backend.provider_client import LlamaCppClient
from tools.llamacpp_backend.chat_templates import gemma_thinking_template

RUNTIME = {'aliases': ['fixture'], 'server_alias': 'fixture', 'context': 32768,
           'draft_tokens': 0, 'thinking_default': True, 'family': 'gemma4'}


class LlamaCppThinkingTests(unittest.TestCase):
    def test_gemma_channel_outside_turn_condition_is_not_duplicated_after_tools(self):
        from jinja2 import Environment
        template = """{%- if add_generation_prompt -%}
{%- if ns.prev_message_type != 'tool_response' -%}
{{- '<|turn>model\\n' -}}
{%- endif -%}
{%- if not enable_thinking | default(false) -%}
{{- '<|channel>thought\\n<channel|>' -}}
{%- endif -%}{%- endif -%}"""
        fixed = gemma_thinking_template(template)
        for previous in ('user', 'tool_response'):
            for enabled in (False, True):
                with self.subTest(previous=previous, enabled=enabled):
                    output = Environment().from_string(fixed).render(
                        add_generation_prompt=True, enable_thinking=enabled,
                        ns={'prev_message_type': previous})
                    expected = '' if previous == 'tool_response' else '<|turn>model\n'
                    expected += '<|channel>thought\n' + ('' if enabled else '<channel|>')
                    self.assertEqual(output, expected)
        self.assertEqual(gemma_thinking_template(fixed), fixed)

    def test_gemma_thinking_token_has_its_own_line_before_system_instructions(self):
        from jinja2 import Environment
        template = """{{- '<|turn>system\\n' -}}
{%- if enable_thinking -%}
{{- '<|think|>' -}}
{%- endif -%}
{{- system -}}
{{- '<turn|>\\n' -}}
{%- if add_generation_prompt -%}
{%- if ns.prev_message_type != 'tool_response' -%}
{{- '<|turn>model\\n' -}}
{%- endif -%}
{%- if not enable_thinking | default(false) -%}
{{- '<|channel>thought\\n<channel|>' -}}
{%- endif -%}{%- endif -%}"""
        fixed = gemma_thinking_template(template)
        render = Environment().from_string(fixed).render
        enabled = render(system='Answer briefly.', enable_thinking=True, add_generation_prompt=False)
        disabled = render(system='Answer briefly.', enable_thinking=False, add_generation_prompt=False)
        self.assertEqual(enabled, '<|turn>system\n<|think|>\nAnswer briefly.<turn|>\n')
        self.assertEqual(disabled, '<|turn>system\nAnswer briefly.<turn|>\n')
        self.assertEqual(gemma_thinking_template(fixed), fixed)

    def test_reasoning_budget_reserves_final_answer_tokens_and_respects_disabled_thinking(self):
        with LlamaCppClient('http://127.0.0.1',RUNTIME) as client:
            auto=client.build_request('fixture',[],think=True,options={'num_predict':4096})
            explicit=client.build_request('fixture',[],think=True,options={'num_predict':4096,'thinking_budget':512})
            clamped=client.build_request('fixture',[],think=True,options={'num_predict':512,'thinking_budget':5000})
            off=client.build_request('fixture',[],think=False,options={'thinking_budget':512})
        self.assertEqual(auto['reasoning_budget_tokens'],3072)
        self.assertEqual(explicit['reasoning_budget_tokens'],512)
        self.assertEqual(clamped['reasoning_budget_tokens'],384)
        self.assertNotIn('reasoning_budget_tokens',off)

    def test_server_diagnostic_reaches_streaming_and_nonstreaming_callers(self):
        def handler(request):
            return httpx.Response(400,json={'error':{'message':'draft model vocabulary mismatch'}})
        with LlamaCppClient('http://127.0.0.1',RUNTIME,transport=httpx.MockTransport(handler)) as client:
            for stream in (True,False):
                with self.subTest(stream=stream),self.assertRaisesRegex(httpx.HTTPStatusError,'draft model vocabulary mismatch'):
                    result=client.chat(model='fixture',messages=[],stream=stream)
                    if stream:list(result)

    def test_enabled_thinking_uses_native_template_control_without_mutating_history(self):
        messages = [{'role': 'system', 'content': 'Answer ordinary questions directly.'},
                    {'role': 'user', 'content': '17 times 23?'}]
        original = copy.deepcopy(messages)
        with LlamaCppClient('http://127.0.0.1', RUNTIME) as client:
            on = client.build_request('fixture', messages, think=True)
            off = client.build_request('fixture', messages, think=False)
        self.assertEqual(messages, original)
        self.assertEqual(on['messages'], original)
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
        with patch('App.verna_core.inference_client', side_effect=factory):
            result = core._consultar_modelo_streaming({'model': 'fixture', 'messages': core.historico,
                'think': True, 'options': {'num_ctx': 32768}}, timeout=5)
        self.assertEqual(''.join(thoughts), 'Checking the multiplication. The result is 391.')
        self.assertEqual(result['message']['content'], '391')
        self.assertEqual(''.join(e['text'] for e in text if e['kind'] == 'delta'), '391')
        self.assertEqual(next(e['used'] for e in text if e['kind'] == 'context'), 4430)
        self.assertNotIn('THINKING MODE IS ON',requests[0]['messages'][0]['content'])
        self.assertEqual(result['message']['thinking'], ''.join(thoughts))

    def test_context_and_speed_update_while_the_model_is_still_thinking(self):
        text = []
        events = [{'choices': [{'delta': {'reasoning_content': 'step '}}],
                   'timings': {'cache_n': 4000, 'prompt_n': 400, 'predicted_n': n, 'predicted_per_second': 8.0}}
                  for n in (1, 2)]
        events += [{'choices': [{'delta': {'content': 'done'}, 'finish_reason': 'stop'}]},
                   {'choices': [], 'usage': {'prompt_tokens': 4400, 'completion_tokens': 3}}]

        def factory(**kwargs):
            body = ''.join('data: ' + json.dumps(e) + '\n\n' for e in events) + 'data: [DONE]\n\n'
            return LlamaCppClient('http://127.0.0.1', RUNTIME,
                                  transport=httpx.MockTransport(lambda r: httpx.Response(200, text=body)))

        core = VernaCore(None, persistir=False, on_texto=text.append)
        with patch('App.verna_core.inference_client', side_effect=factory):
            core._consultar_modelo_streaming({'model': 'fixture', 'messages': core.historico,
                'think': True, 'options': {'num_ctx': 32768}}, timeout=5)
        live = [e for e in text if e['kind'] == 'context']
        # First live update arrives with the first thought, not after the call ends.
        self.assertEqual((live[0]['used'], live[0]['maximum'], live[0]['rate']), (4401, 32768, 8.0))
        self.assertEqual(live[-1]['used'], 4403)

    def test_old_gemma_template_prefills_native_channel_and_is_idempotent(self):
        template = """{%- if add_generation_prompt -%}
{%- if ns.prev_message_type != 'tool_response' and ns.prev_message_type != 'tool_call' -%}
{{- '<|turn>model\\n' -}}
{%- if not enable_thinking | default(false) -%}
{{- '<|channel>thought\\n<channel|>' -}}
{%- endif -%}{%- endif -%}{%- endif -%}"""
        fixed = gemma_thinking_template(template)
        self.assertNotEqual(fixed, template)
        self.assertIn("{%- else -%}{{- '<|channel>thought\\n' -}}",fixed)
        self.assertIn("ns.prev_message_type == 'tool_response'",fixed)
        self.assertEqual(gemma_thinking_template(fixed),fixed)
        self.assertEqual(gemma_thinking_template('{{ messages }}'), '{{ messages }}')

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
