"""Copied into Verna tests; all tests use mocks and dispatch no tools."""
import unittest
from unittest.mock import Mock,patch
from App.verna_core import VernaCore,opcoes_nivel_thinking
from tools import ollama_support
from tools.llamacpp_backend.provider_client import ResponseView

class OptionalProviderIntegrationTests(unittest.TestCase):
    def test_legacy_factory_remains_default(self):
        with patch.object(ollama_support,'BACKEND','ollama'),patch.object(ollama_support,'Client') as original,patch('tools.llamacpp_backend.factory.create_client') as alternative:
            wrapper=ollama_support.ollama_client(timeout=5)
            self.assertIs(wrapper.client,original.return_value);alternative.assert_not_called()
    def test_opt_in_factory_does_not_modify_legacy_embed_client(self):
        with patch.object(ollama_support,'BACKEND','llamacpp'),patch.object(ollama_support,'Client') as original,patch('tools.llamacpp_backend.factory.create_client',return_value=Mock()) as alternative:
            wrapper=ollama_support.ollama_client(timeout=5)
            self.assertIs(wrapper.client,alternative.return_value)
            self.assertIs(alternative.call_args.args[0],original.return_value)
    def test_ui_lists_only_verified_boolean_thinking(self):
        with patch.object(ollama_support,'BACKEND','llamacpp'),patch('tools.llamacpp_backend.factory.metadata',return_value={'thinking_values':[False,True]}):
            self.assertEqual({v['value'] for v in opcoes_nivel_thinking()},{'ligado','desligado'})
    def test_stream_keeps_tool_identity_and_separate_thinking(self):
        core=VernaCore(None,persistir=False);thoughts=[];core._on_pensamento=thoughts.append
        calls=[{'id':'stable-call','type':'function','function':{'name':'inspect_artifact','arguments':{'artifact_id':'CANARY-731'}}}]
        stream=[ResponseView({'message':{'role':'assistant','thinking':'actual reasoning','content':''},'done':False}),
                ResponseView({'message':{'role':'assistant','content':'','tool_calls':calls},'done':True,'done_reason':'stop','eval_count':9})]
        with patch('App.verna_core.dispatch') as dispatch:
            result=core._acumular_stream(iter(stream),{'role':'assistant','content':''},{},{'thinking_chars':0})
        self.assertEqual(result['message']['tool_calls'][0]['id'],'stable-call');self.assertEqual(thoughts,['actual reasoning']);dispatch.assert_not_called()
if __name__=='__main__':unittest.main()
