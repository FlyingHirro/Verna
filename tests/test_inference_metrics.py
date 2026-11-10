import unittest
from unittest.mock import Mock,patch
from tools.llamacpp_backend.openai_stream import verna_chunks
from tools.llamacpp_backend.provider_client import normalize_complete
from tools.inference_metrics import runtime_snapshot
from tools.llamacpp_backend import factory

class InferenceMetricsTests(unittest.TestCase):
    def test_stream_keeps_server_timings_on_usage_only_event(self):
        events=[{'choices':[{'delta':{'content':'ok'},'finish_reason':'stop'}]},
                {'choices':[],'usage':{'prompt_tokens':10,'completion_tokens':20},'timings':{'prompt_ms':250,'predicted_ms':800}}]
        result=list(verna_chunks(events,'fixture'))[-1]
        self.assertEqual(result['eval_duration'],800000000)
        self.assertEqual(result['prompt_eval_duration'],250000000)
        self.assertEqual(result['eval_count'],20)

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
