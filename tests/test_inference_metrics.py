import unittest
import json
import sqlite3
import tempfile
from pathlib import Path
from contextlib import closing
from unittest.mock import Mock,patch
from tools.llamacpp_backend.openai_stream import verna_chunks
from tools.llamacpp_backend.provider_client import normalize_complete
from tools.inference_metrics import runtime_snapshot
from tools.llamacpp_backend import factory

class InferenceMetricsTests(unittest.TestCase):
    def test_legacy_telemetry_is_copied_to_the_inference_store_without_losing_history(self):
        from tools import inference_telemetry as telemetry
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);legacy=root/'ollama-requests.sqlite3'
            with closing(sqlite3.connect(legacy)) as db, db:
                db.execute('CREATE TABLE requests(id INTEGER PRIMARY KEY,request_id TEXT,metadata TEXT NOT NULL)')
                db.execute('INSERT INTO requests VALUES (1,?,?)',('old',json.dumps({'request_id':'old','status':'ok'})))
            with patch.object(telemetry,'DB_PATH',root/'inference-requests.sqlite3'):
                self.assertEqual(telemetry.recent()[0]['request_id'],'old')
                telemetry.record({'request_id':'new','status':'ok'})
                self.assertEqual([r['request_id'] for r in telemetry.recent()],['new','old'])
            with closing(sqlite3.connect(legacy)) as db:self.assertEqual(db.execute('SELECT count(*) FROM requests').fetchone()[0],1)

    def test_stream_keeps_server_timings_on_usage_only_event(self):
        events=[{'choices':[{'delta':{'content':'ok'},'finish_reason':'stop'}]},
                {'choices':[],'usage':{'prompt_tokens':10,'completion_tokens':20},'timings':{'prompt_ms':250,'predicted_ms':800}}]
        result=list(verna_chunks(events,'fixture'))[-1]
        self.assertEqual(result['eval_duration'],800000000)
        self.assertEqual(result['prompt_eval_duration'],250000000)
        self.assertEqual(result['eval_count'],20)

    def test_stream_assembles_tool_arguments_from_many_fragments(self):
        content='x'*3000
        text=json.dumps({'path':'a.py','content':content})
        events=[{'choices':[{'delta':{'tool_calls':[{'index':0,'id':'c1','function':{'name':'write_file','arguments':''}}]}}]}]
        events+=[{'choices':[{'delta':{'tool_calls':[{'index':0,'function':{'arguments':text[i:i+3]}}]}}]} for i in range(0,len(text),3)]
        events+=[{'choices':[{'delta':{},'finish_reason':'tool_calls'}]}]
        call=list(verna_chunks(events,'fixture'))[-1]['message']['tool_calls'][0]
        self.assertEqual(call['function'],{'name':'write_file','arguments':{'path':'a.py','content':content}})

    def test_stream_reports_live_progress_from_per_token_timings(self):
        events=[{'choices':[{'delta':{'reasoning_content':'hm'}}],
                 'timings':{'cache_n':900,'prompt_n':100,'predicted_n':5,'predicted_per_second':12.5}},
                {'choices':[{'delta':{'content':'ok'},'finish_reason':'stop'}]},
                {'choices':[],'usage':{'prompt_tokens':1000,'completion_tokens':6}}]
        chunks=list(verna_chunks(events,'fixture'))
        self.assertEqual(chunks[0]['progress'],{'prompt_tokens':1000,'generated_tokens':5,'tokens_per_second':12.5})
        self.assertNotIn('progress',chunks[1])

    def test_streaming_request_asks_for_per_token_timings(self):
        from tools.llamacpp_backend.provider_client import LlamaCppClient
        runtime={'aliases':['fixture'],'server_alias':'fixture','context':4096,'draft_tokens':0,
                 'thinking_default':True,'family':'qwen35'}
        with LlamaCppClient('http://127.0.0.1',runtime) as client:
            body=client.build_request('fixture',[{'role':'user','content':'Hi'}],stream=True)
        self.assertTrue(body['timings_per_token'])

    def test_complete_keeps_timings_and_does_not_invent_missing_times(self):
        body={'choices':[{'message':{'content':'ok'},'finish_reason':'stop'}],'timings':{'predicted_ms':123}}
        self.assertEqual(normalize_complete(body,'fixture').model_dump()['eval_duration'],123000000)
        body.pop('timings')
        self.assertNotIn('eval_duration',normalize_complete(body,'fixture').model_dump())

    def test_unloaded_snapshot_reads_config_without_starting_runtime(self):
        config={'default_context':32768,'profiles':{'production_v5':{'quantization':'Q4_K_M'}}}
        with patch.object(factory,'configuration',return_value=config),patch.object(factory,'_manager',None),patch.object(factory,'supervisor') as launch:
            result=runtime_snapshot()
        launch.assert_not_called()
        self.assertFalse(result['loaded']);self.assertEqual(result['context_window'],32768)
        self.assertEqual(result['quantization'],'Q4_K_M')

    def test_loaded_snapshot_uses_actual_allocation_and_quantization(self):
        manager=Mock();manager.key=(32468,0)
        manager.current={'process':Mock(pid=123),'key':(32468,0)}
        manager.driver.props={'model_ftype':'Q8_0','default_generation_settings':{'n_ctx':32512}}
        manager.driver.alive.return_value=True
        config={'default_context':32468,'profiles':{'production_v5':{}}}
        with patch.object(factory,'configuration',return_value=config),patch.object(factory,'_manager',manager),patch('tools.inference_metrics.psutil.Process') as process:
            process.return_value.memory_info.return_value.rss=1234
            result=runtime_snapshot()
        self.assertEqual(result['runner_ram'],1234)
        self.assertEqual(result['context_window'],32512)
        self.assertEqual(result['quantization'],'Q8_0')

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())
