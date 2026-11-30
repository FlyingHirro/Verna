"""Strata chat client over a mocked HTTP transport."""
import json
import unittest

import httpx

from tools.strata_backend import client as strata_client
from tools.llamacpp_backend import model_library

TEMPLATE = "{% if enable_thinking %}<think>{% endif %}{{ messages }}"
PROPS = {'default_generation_settings': {'n_ctx': 131072, 'params': {}}, 'model_alias': 'qwen-flash',
         'chat_template': TEMPLATE, 'chat_template_caps': {'supports_tools': True},
         'modalities': {'vision': False}, 'total_slots': 1}
MODELS = {'object': 'list', 'data': [{'id': 'qwen-flash', 'aliases': ['strata']}, {'id': 'strata', 'alias_of': 'qwen-flash'}]}
URL = 'http://127.0.0.1:8080'


def sse(*events):
    return ''.join(f'data: {json.dumps(event)}\n\n' for event in events) + 'data: [DONE]\n\n'


class StrataClientTests(unittest.TestCase):
    def runtime(self):
        return strata_client.descriptor(URL, PROPS, MODELS)

    def make(self, handler, api_key=None):
        client = strata_client.StrataClient(URL, self.runtime(), api_key=api_key, timeout=5)
        client._client._transport = httpx.MockTransport(handler)
        return client

    def test_descriptor_reads_strata_props(self):
        runtime = self.runtime()
        self.assertEqual(runtime['server_alias'], 'qwen-flash')
        self.assertEqual(runtime['aliases'], {'qwen-flash', 'strata'})
        self.assertEqual(runtime['context'], 131072)
        self.assertEqual(runtime['draft_tokens'], 0)
        self.assertEqual(runtime['thinking_values'], [False, True])
        self.assertFalse(runtime['vision_verified'])

    def test_build_request_drops_llama_only_fields(self):
        body = self.make(lambda request: None).build_request(
            model='qwen-flash', messages=[{'role': 'user', 'content': 'hi'}], think=True, stream=True)
        for field in strata_client.LLAMA_ONLY_FIELDS:
            self.assertNotIn(field, body)
        self.assertEqual(set(strata_client.LLAMA_ONLY_FIELDS), {'cache_prompt', 'reasoning_format', 'timings_per_token'})
        self.assertEqual(body['chat_template_kwargs'], {'enable_thinking': True})
        self.assertEqual(body['stream_options'], {'include_usage': True})
        self.assertIn('reasoning_budget_tokens', body)  # Strata honours the thinking budget.

    def test_hardcoded_sampling_defaults_are_left_to_strata(self):
        client = self.make(lambda request: None)
        body = client.build_request(model='qwen-flash', messages=[{'role': 'user', 'content': 'hi'}])
        for field in ('temperature', 'top_k', 'top_p', 'min_p', 'repeat_penalty', 'repeat_last_n'):
            self.assertNotIn(field, body)
        explicit = client.build_request(model='qwen-flash', messages=[{'role': 'user', 'content': 'hi'}],
                                        options={'temperature': 0.2, 'num_predict': 64})
        self.assertEqual(explicit['temperature'], 0.2)
        self.assertEqual(explicit['max_tokens'], 64)
        self.assertNotIn('top_k', explicit)

    def test_authorization_header_sent_when_key_set(self):
        seen = []
        def handler(request):
            seen.append(request.headers.get('authorization'))
            return httpx.Response(200, json={'choices': [{'message': {'content': 'ok'}, 'finish_reason': 'stop'}],
                                             'usage': {'prompt_tokens': 3, 'completion_tokens': 1}})
        result = self.make(handler, api_key='sk-1').chat(model='qwen-flash', messages=[{'role': 'user', 'content': 'hi'}])
        self.assertEqual(seen, ['Bearer sk-1'])
        self.assertEqual(result.message.content, 'ok')

    def test_no_authorization_header_without_key(self):
        seen = []
        def handler(request):
            seen.append(request.headers.get('authorization'))
            return httpx.Response(200, json={'choices': [{'message': {'content': 'ok'}, 'finish_reason': 'stop'}]})
        self.make(handler).chat(model='qwen-flash', messages=[{'role': 'user', 'content': 'hi'}])
        self.assertEqual(seen, [None])

    def test_streaming_reuses_openai_stream(self):
        events = sse({'choices': [{'delta': {'reasoning_content': 'hmm'}, 'finish_reason': None}]},
                     {'choices': [{'delta': {'content': 'Olá'}, 'finish_reason': None}]},
                     {'choices': [{'delta': {}, 'finish_reason': 'stop'}]},
                     {'choices': [], 'usage': {'prompt_tokens': 5, 'completion_tokens': 2}})
        handler = lambda request: httpx.Response(200, text=events, headers={'content-type': 'text/event-stream'})
        chunks = [c.model_dump() for c in self.make(handler).chat(
            model='qwen-flash', messages=[{'role': 'user', 'content': 'hi'}], think=True, stream=True)]
        self.assertEqual(''.join(c['message'].get('thinking') or '' for c in chunks), 'hmm')
        self.assertEqual(''.join(c['message'].get('content') or '' for c in chunks), 'Olá')
        self.assertEqual(chunks[-1]['context_window'], 131072)

    def test_refuses_non_loopback_url(self):
        with self.assertRaises(ValueError):
            strata_client.StrataClient('http://10.0.0.5:8080', self.runtime())

    def test_show_checks_identity_and_reports_tools(self):
        handler = lambda request: httpx.Response(200, json=PROPS)
        shown = self.make(handler).show('qwen-flash').model_dump()
        self.assertIn('tools', shown['capabilities'])
        self.assertIn('thinking', shown['capabilities'])
        changed = lambda request: httpx.Response(200, json={**PROPS, 'model_alias': 'other'})
        with self.assertRaises(ValueError):
            self.make(changed).show('qwen-flash')


class TemplateThinkingTests(unittest.TestCase):
    def test_thinking_from_template_matches_previous_metadata(self):
        self.assertEqual(model_library.thinking_from_template('{% if enable_thinking %}x{% endif %}'),
                         {'thinking_values': [False, True], 'thinking_default': True, 'thinking_toggle': True})
        self.assertEqual(model_library.thinking_from_template('<think>'),
                         {'thinking_values': [True], 'thinking_default': True, 'thinking_toggle': False})
        self.assertEqual(model_library.thinking_from_template(''),
                         {'thinking_values': [False], 'thinking_default': False, 'thinking_toggle': False})
        effort = "{% if reasoning_effort not in ('low', 'medium', 'high') %}{% endif %}{{ enable_thinking }}"
        self.assertEqual(model_library.thinking_from_template(effort)['thinking_values'], [False, 'low', 'medium', 'high'])
        self.assertEqual(model_library.thinking_from_template(effort)['thinking_default'], 'medium')

    def test_effort_alias_the_template_maps_is_offered(self):
        # Gyro-S (Qwen) declares xhigh/medium/low but maps 'high' onto 'xhigh'.
        effort = ("{%- set resolved_reasoning_effort = reasoning_effort|default('xhigh') %}"
                  "{%- if resolved_reasoning_effort == 'high' %}"
                  "    {%- set resolved_reasoning_effort = 'xhigh' %}{%- endif %}"
                  "{%- if resolved_reasoning_effort not in ('xhigh', 'medium', 'low') %}{%- endif %}"
                  "{{ enable_thinking }}")
        self.assertEqual(model_library.thinking_from_template(effort)['thinking_values'],
                         [False, 'low', 'medium', 'high', 'xhigh'])

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
