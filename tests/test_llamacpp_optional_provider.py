"""Default backend routing; all transports are mocked and dispatch no tools."""
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, MagicMock, patch
import httpx
from App.verna_core import VernaCore,opcoes_nivel_thinking
from tools import ollama_support
from tools.llamacpp_backend.provider_client import ResponseView

class ProviderIntegrationTests(unittest.TestCase):
    def test_default_client_imports_and_constructs_without_ollama_sdk(self):
        env = dict(os.environ, VERNA_BACKEND='llamacpp')
        source = """import sys
sys.modules['ollama'] = None
from unittest.mock import patch, Mock
from tools import ollama_support
from App.verna_core import VernaCore
with patch('tools.llamacpp_backend.factory.create_client', return_value=Mock()) as factory:
    client = ollama_support.ollama_client()
    assert factory.call_args.args[0] is None
assert ollama_support.Client is None
"""
        subprocess.run([sys.executable, '-c', source],env=env,capture_output=True,text=True,check=True)

    def test_llamacpp_is_default_without_environment_override(self):
        env = dict(os.environ)
        env.pop('VERNA_BACKEND', None)
        result = subprocess.run([sys.executable, '-c', 'from tools.model_config import BACKEND; print(BACKEND)'],
                                capture_output=True, text=True, env=env, check=True)
        self.assertEqual(result.stdout.strip(), 'llamacpp')

    def test_legacy_factory_remains_available_by_override(self):
        with patch.object(ollama_support,'BACKEND','ollama'),patch.object(ollama_support,'Client') as original,patch('tools.llamacpp_backend.factory.create_client') as alternative:
            wrapper=ollama_support.ollama_client(timeout=5)
            self.assertIs(wrapper.client,original.return_value);alternative.assert_not_called()
    def test_llamacpp_factory_never_constructs_ollama_client(self):
        with patch.object(ollama_support,'BACKEND','llamacpp'),patch.object(ollama_support,'Client') as original,patch('tools.llamacpp_backend.factory.create_client',return_value=Mock()) as alternative:
            wrapper=ollama_support.ollama_client(timeout=5)
            self.assertIs(wrapper.client,alternative.return_value)
            self.assertIsNone(alternative.call_args.args[0])
            original.assert_not_called()

    def test_project_configuration_is_loaded_without_environment_setup(self):
        from tools.llamacpp_backend import factory
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.runtime').mkdir()
            config = {'host':'127.0.0.1', 'feature_smoke_verified':True, 'artifact_workspace':str(root),
                      'profiles':{'production_v5':{'alias':'fixture'}}}
            (root / '.runtime/llamacpp.json').write_text(json.dumps(config), encoding='utf-8')
            with patch.dict(os.environ, {'VERNA_LLAMACPP_CONFIG':''}), patch.object(factory, '_config', None), \
                 patch.object(factory, '__file__', str(root / 'tools/llamacpp_backend/factory.py')):
                self.assertEqual(factory.configuration(), config)

    def test_retired_raw_transport_is_rejected(self):
        from tools.llamacpp_backend.factory import transport
        self.assertEqual(transport({}), 'native')
        with self.assertRaises(ValueError): transport({'transport':'raw'})

    def test_measured_stream_and_embeddings_use_only_llamacpp(self):
        from tools.llamacpp_backend.managed_client import ManagedClient
        from tools.llamacpp_backend import factory
        descriptor = {'url':'http://127.0.0.1:18547', 'context':131072, 'draft_tokens':2,
                      'aliases':['fixture'], 'server_alias':'fixture', 'thinking_default':True}
        supervisor = Mock()
        supervisor.lease.side_effect = lambda *args: contextlib.nullcontext(descriptor)
        encoder = Mock()
        encoder.lease.side_effect = lambda *args: contextlib.nullcontext(descriptor)
        legacy = MagicMock()
        legacy.embed.return_value = ResponseView({'embeddings':[[0.1, 0.2]]})
        requests, records = [], []
        call = {'index':0, 'id':'stable-call', 'function':{'name':'inspect_artifact', 'arguments':'{"artifact_id":"CANARY-731"}'}}
        def handler(request):
            requests.append(json.loads(request.content))
            if request.url.path == '/v1/embeddings':
                return httpx.Response(200,json={'data':[{'index':0,'embedding':[0.1,0.2]}]})
            events = [
                {'choices':[{'delta':{'reasoning_content':'Checking'}, 'finish_reason':None}]},
                {'choices':[{'delta':{'tool_calls':[call]}, 'finish_reason':'tool_calls'}]},
                {'choices':[], 'usage':{'prompt_tokens':10, 'completion_tokens':20}}]
            return httpx.Response(200, text=''.join('data: '+json.dumps(e)+'\n\n' for e in events)+'data: [DONE]\n\n')
        def create_client(original, timeout, client_kwargs):
            return ManagedClient(supervisor, {'embedding':{'alias':'encoder'},'draft':'fixture'}, None, timeout, client_kwargs)
        with patch.object(ollama_support, 'BACKEND', 'llamacpp'), patch.object(factory, 'create_client', side_effect=create_client), \
             patch.object(ollama_support.ollama_telemetry, 'record', side_effect=records.append), \
             patch.object(factory,'embedding_supervisor',return_value=encoder):
            with ollama_support.ollama_client(transport=httpx.MockTransport(handler)) as client:
                chunks = list(client.chat(model='fixture', messages=[{'role':'user','content':'Inspect'}],
                                          stream=True, think=True, options={'num_ctx':131072,'draft_num_predict':2}))
                self.assertEqual(client.embed(model='encoder', input='text').model_dump()['embeddings'], [[0.1,0.2]])
        self.assertEqual(chunks[0].model_dump()['message']['thinking'], 'Checking')
        self.assertEqual(chunks[-1].model_dump()['message']['tool_calls'][0]['id'], 'stable-call')
        self.assertTrue(requests[0]['chat_template_kwargs']['enable_thinking'])
        self.assertEqual((records[0]['backend'], records[0]['status'], records[0]['eval_count']), ('llamacpp','ok',20))
        self.assertEqual(records[1]['backend'], 'llamacpp')
        legacy.chat.assert_not_called()
        legacy.embed.assert_not_called()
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
