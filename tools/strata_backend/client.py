"""Chat with a Strata server through its OpenAI-compatible API.

Strata takes the same request shape Verna already sends llama-server, minus a few
llama.cpp-only fields, so the llama.cpp client's request builder and stream parser
are reused unchanged.
"""
from tools.llamacpp_backend.model_library import thinking_from_template
from tools.llamacpp_backend.openai_stream import raise_http_error
from tools.llamacpp_backend.provider_client import LlamaCppClient, ResponseView

# Fields only llama-server understands; Strata has its own prompt cache and reasoning parser.
LLAMA_ONLY_FIELDS = ('cache_prompt', 'reasoning_format', 'timings_per_token')
# Sampling the llama.cpp builder always fills in. A Strata preset carries the model's tuned
# sampling (and its drafter is fastest with it), so these go only when Verna sets them.
SAMPLING_FIELDS = ('temperature', 'top_k', 'top_p', 'min_p', 'repeat_penalty', 'repeat_last_n')


def descriptor(url, props, models):
    """A runtime descriptor shaped like the llama.cpp one, from Strata's /props and /v1/models."""
    alias = props['model_alias']
    aliases = {alias}
    for row in (models or {}).get('data') or []:
        if row.get('id') == alias or row.get('alias_of') == alias:
            aliases.add(row['id'])
            aliases.update(row.get('aliases') or ())
    thinking = thinking_from_template(props.get('chat_template') or '')
    return {'url': url, 'aliases': aliases, 'server_alias': alias,
            'context': int(props['default_generation_settings']['n_ctx']), 'draft_tokens': 0,
            **thinking, 'thinking_verified': True,
            'vision_verified': bool((props.get('modalities') or {}).get('vision')),
            'tools': bool((props.get('chat_template_caps') or {}).get('supports_tools')),
            'family': 'strata', 'model_path': props.get('model_path')}


class StrataClient(LlamaCppClient):
    def __init__(self, url, runtime, api_key=None, timeout=120, **kwargs):
        if api_key:
            kwargs['headers'] = {**(kwargs.get('headers') or {}), 'Authorization': f'Bearer {api_key}'}
        super().__init__(url, runtime, timeout=timeout, **kwargs)

    def build_request(self, model, messages, **kwargs):
        body = super().build_request(model, messages, **kwargs)
        explicit = set(kwargs.get('options') or {})
        for field in LLAMA_ONLY_FIELDS + tuple(f for f in SAMPLING_FIELDS if f not in explicit):
            body.pop(field, None)
        return body

    def show(self, model):
        if model not in self.runtime['aliases']:
            raise ValueError('Unknown local model alias')
        response = self._client.get('props')
        raise_http_error(response)
        props = response.json()
        if props.get('model_alias') != self.runtime['server_alias']:
            raise ValueError('Runtime identity changed')
        capabilities = ['completion']
        if (props.get('chat_template_caps') or {}).get('supports_tools'):
            capabilities.append('tools')
        if any(self.runtime['thinking_values']):
            capabilities.append('thinking')
        if self.runtime.get('vision_verified'):
            capabilities.append('vision')
        return ResponseView({'details': {'family': 'strata'}, 'capabilities': capabilities,
                             'thinking': {'values': self.runtime['thinking_values'],
                                          'default': self.runtime['thinking_default']},
                             'modelinfo': {'strata.context': self.runtime['context']}, 'parameters': '',
                             'template': props.get('chat_template', '')})
