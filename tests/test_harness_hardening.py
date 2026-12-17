"""Exercise evidence, process ownership, recovery and native source access."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import psutil
from PIL import Image

from App.verna_core import VernaCore
from tools import action_log, action_history, execution_control, run_tests, tool_result, verify_artifact
from tools.execute_code import run as execute
from tools.verification import VerificationState

# The node runner tests drive the real `node` executable; skip cleanly when the
# runtime is not installed instead of failing on FileNotFoundError.
NODE_AVAILABLE = shutil.which('node') is not None

def setUpModule():
    # Tests that build a core without a fixed level must not inherit the user's saved level.
    from tools import permissions
    unittest.enterModuleContext(permissions.pinned('ask'))


class HarnessHardeningTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.audit=patch.object(action_log,'DB_PATH',self.root/'audit.sqlite3')
        self.audit.start();self.addCleanup(self.audit.stop)

    @unittest.skipUnless(NODE_AVAILABLE, 'node is not on PATH')
    def test_node_tests_cover_changed_javascript_and_invalidate_after_edit(self):
        impl=self.root/'value.js';impl.write_text('module.exports=1;',encoding='utf-8')
        (self.root/'test_value.js').write_text("const t=require('node:test');const a=require('node:assert/strict');t('value',()=>a.equal(require('./value.js'),2));",encoding='utf-8')
        state=VerificationState(self.root)
        impl.write_text('module.exports=2;',encoding='utf-8')
        self.assertIn('run_tests',state.completion_error())
        result=json.loads(run_tests.run({'project':str(self.root),'start_dir':'.','runner':'node'}))
        self.assertTrue(result['passed'],result)
        state.receipt=run_tests.take_receipt(result['receipt_id'])
        self.assertIsNone(state.completion_error())
        impl.write_text('module.exports=3;',encoding='utf-8')
        self.assertIsNotNone(state.completion_error())

    def test_python_tests_can_assert_css_and_config_contents(self):
        css=self.root/'style.css';css.write_text('old',encoding='utf-8')
        (self.root/'test_ui.py').write_text("import unittest\nfrom pathlib import Path\nclass UI(unittest.TestCase):\n def test_color(self):\n  self.assertEqual(Path('style.css').read_text(), 'body { color: red; }')\n",encoding='utf-8')
        state=VerificationState(self.root);css.write_text('body { color: red; }',encoding='utf-8')
        result=json.loads(run_tests.run({'project':str(self.root),'start_dir':'.'}))
        self.assertTrue(result['passed'],result)
        state.receipt=run_tests.take_receipt(result['receipt_id'])
        self.assertIn(str(css),state.receipt['tested_files'])
        self.assertIsNone(state.completion_error())

    @unittest.skipUnless(NODE_AVAILABLE, 'node is not on PATH')
    def test_node_assertions_can_inspect_css_assets(self):
        css=self.root/'style.css';css.write_text('old',encoding='utf-8')
        (self.root/'test_css.js').write_text("const t=require('node:test');const a=require('node:assert/strict');t('CSS',()=>a.equal(require('node:fs').readFileSync('style.css','utf8'),'new'));",encoding='utf-8')
        state=VerificationState(self.root);css.write_text('new',encoding='utf-8')
        result=json.loads(run_tests.run({'project':str(self.root),'runner':'node','start_dir':'.'}))
        self.assertTrue(result['passed'],result)
        state.receipt=run_tests.take_receipt(result['receipt_id'])
        self.assertIn(str(css),state.receipt['tested_files'])
        self.assertIsNone(state.completion_error())

    @unittest.skipUnless(NODE_AVAILABLE, 'node is not on PATH')
    def test_mixed_python_node_evidence_is_combined(self):
        py=self.root/'value.py';js=self.root/'value.js'
        py.write_text('VALUE=1',encoding='utf-8');js.write_text('module.exports=1;',encoding='utf-8')
        (self.root/'test_value.py').write_text('import unittest\nimport value\nclass Value(unittest.TestCase):\n def test_actual(self):self.assertEqual(value.VALUE,2)\n',encoding='utf-8')
        (self.root/'test_value.js').write_text("require('node:test')('actual',()=>require('node:assert/strict').equal(require('./value.js'),2));",encoding='utf-8')
        state=VerificationState(self.root);py.write_text('VALUE=2',encoding='utf-8');js.write_text('module.exports=2;',encoding='utf-8')
        for runner in ('python','node'):
            result=json.loads(run_tests.run({'project':str(self.root),'runner':runner,'start_dir':'.'}))
            self.assertTrue(result['passed'],result)
            state.receipt=run_tests.take_receipt(result['receipt_id'])
        self.assertIsNone(state.completion_error())

    @unittest.skipUnless(NODE_AVAILABLE, 'node is not on PATH')
    def test_normal_chat_accepts_actual_node_verification(self):
        path=self.root/'value.js';path.write_text('module.exports=1;',encoding='utf-8')
        (self.root/'test_value.js').write_text("require('node:test')('value',()=>require('node:assert/strict').equal(require('./value.js'),2));",encoding='utf-8')
        core=VernaCore(None,persistir=False,confirm=lambda *_:True);core._project_folder=str(self.root)
        responses=[]
        for name,args in [('file_ops',{'action':'edit','path':str(path),'find':'module.exports=1','replacement':'module.exports=2'}),
                          ('run_tests',{'project':str(self.root),'runner':'node','start_dir':'.'})]:
            responses.append({'message':{'role':'assistant','content':'','tool_calls':[{'function':{'name':name,'arguments':args}}]}})
        responses.append({'message':{'role':'assistant','content':'Verified result'}})
        with patch.object(core,'_preparar_toolkit'),patch.object(core,'_consultar_com_recuperacao',side_effect=responses):
            answer=core.enviar_mensagem('Fix and test value')
        self.assertEqual(answer,'Verified result')
        self.assertFalse(core._task_exhausted)

    @unittest.skipUnless(NODE_AVAILABLE, 'node is not on PATH')
    def test_node_zero_tests_and_failing_tests_cannot_pass(self):
        empty=json.loads(run_tests.run({'project':str(self.root),'start_dir':'.','runner':'node'}))
        self.assertFalse(empty['passed'])
        (self.root/'test_bad.js').write_text("require('node:test')('bad',()=>{throw Error('fail')});",encoding='utf-8')
        result=json.loads(run_tests.run({'project':str(self.root),'start_dir':'.','runner':'node'}))
        self.assertFalse(result['passed']);self.assertGreater(result['failures'],0)

    def test_artifact_receipt_checks_decoding_and_actual_bytes(self):
        path=self.root/'image.png';state=VerificationState(self.root);state.watch(path)
        Image.new('RGB',(16,16),'red').save(path)
        self.assertIn('verify_artifact',state.completion_error())
        report=json.loads(verify_artifact.run({'path':str(path)}))
        evidence=verify_artifact.take_receipt(report['receipt_id'])
        state.artifact_receipts[str(path)]=evidence
        self.assertIsNone(state.completion_error())
        path.write_bytes(b'invalid PNG')
        self.assertIsNotNone(state.completion_error())
        with self.assertRaises(Exception):verify_artifact.run({'path':str(path)})

    def test_image_verification_rejects_truncated_jpeg_pixel_data(self):
        path=self.root/'broken.jpg';Image.new('RGB',(100,100),'red').save(path)
        path.write_bytes(path.read_bytes()[:-20])
        with self.assertRaises(Exception):verify_artifact.run({'path':str(path)})

    def test_document_and_deletion_assertions_require_real_postconditions(self):
        path=self.root/'report.md';path.write_text('before',encoding='utf-8');state=VerificationState(self.root)
        path.write_text('verified result',encoding='utf-8')
        with self.assertRaises(ValueError):verify_artifact.run({'path':str(path),'contains':'invented'})
        report=json.loads(verify_artifact.run({'path':str(path),'contains':'verified result'}))
        state.artifact_receipts[str(path)]=verify_artifact.take_receipt(report['receipt_id'])
        self.assertIsNone(state.completion_error())

        path.unlink();self.assertIsNotNone(state.completion_error())
        report=json.loads(verify_artifact.run({'path':str(path),'exists':False}))
        state.artifact_receipts[str(path)]=verify_artifact.take_receipt(report['receipt_id'])
        self.assertIsNone(state.completion_error())

    def test_generated_output_name_is_registered_and_requires_verification(self):
        core=VernaCore(None,persistir=False);core._project_folder=str(self.root)
        path=self.root/'outputs'/'generated.png'
        def generate():
            path.parent.mkdir();Image.new('RGB',(8,8),'blue').save(path)
            return 'Chart saved at '+str(path)
        core._run_recorded_tool('create_chart',{},generate)
        self.assertIn(str(path),core._verification.watched)
        self.assertIn('verify_artifact',core._verification.completion_error())
        args={'path':str(path)}
        core._run_recorded_tool('verify_artifact',args,lambda:verify_artifact.run(args))
        self.assertIsNone(core._verification.completion_error())

    def test_file_timeout_stays_retryable_and_postcondition_can_resolve_it(self):
        core=VernaCore(None,persistir=False,confirm=lambda *_:True);core._project_folder=str(self.root)
        path=self.root/'partial.txt';args={'action':'write','path':str(path),'text':'committed'}
        def uncertain_write():
            path.write_text('committed',encoding='utf-8')
            return {'timed_out':True}
        core._run_recorded_tool('file_ops',args,uncertain_write)
        self.assertTrue(core._failed_mutations)
        with patch('App.verna_core.dispatch',return_value='ok') as dispatch:
            result=tool_result.normalize(core._executar_uma_chamada('file_ops',args))
        self.assertTrue(result['ok']);dispatch.assert_called_once()
        verify={'path':str(path),'contains':'committed'}
        core._run_recorded_tool('verify_artifact',verify,lambda:verify_artifact.run(verify))
        self.assertEqual(core._failed_mutations,{})
        self.assertIsNone(core._verification.completion_error())

    def test_child_is_terminated_even_when_command_parent_exits_normally(self):
        pidfile=self.root/'child.pid'
        code=f"import subprocess,sys\nfrom pathlib import Path\np=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])\nPath({str(pidfile)!r}).write_text(str(p.pid))\n"
        result=json.loads(execute({'language':'python','code':code}))
        self.assertEqual(result['exit_code'],0,result)
        pid=int(pidfile.read_text())
        if psutil.pid_exists(pid):
            try:psutil.Process(pid).wait(timeout=3)
            except psutil.NoSuchProcess:pass
        self.assertFalse(psutil.pid_exists(pid))

    def test_cancel_kills_command_and_descendants(self):
        pidfile=self.root/'cancel.pid';stop=threading.Event()
        code=f"import subprocess,sys,time\nfrom pathlib import Path\np=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])\nPath({str(pidfile)!r}).write_text(str(p.pid))\ntime.sleep(60)\n"
        def cancel():
            for _ in range(100):
                if pidfile.exists():break
                time.sleep(.02)
            stop.set()
        worker=threading.Thread(target=cancel);worker.start()
        try:
            with execution_control.scope(execution_control.ExecutionControl(stop)):
                with self.assertRaises(execution_control.OperationStopped):execute({'language':'python','code':code})
        finally:worker.join(3)
        pid=int(pidfile.read_text())
        if psutil.pid_exists(pid):
            try:psutil.Process(pid).wait(timeout=3)
            except psutil.NoSuchProcess:pass
        self.assertFalse(psutil.pid_exists(pid))

    def test_file_failures_do_not_lock_out_retries_and_each_call_checks_approval(self):
        core=VernaCore(None,persistir=False,confirm=lambda *_:True)
        args={'action':'edit','path':str(self.root/'missing.txt'),'find':'a','replacement':'b'}
        for _ in range(2):core._run_recorded_tool('file_ops',args,lambda:core._executar_uma_chamada('file_ops',args))
        with patch('App.verna_core.dispatch',return_value='ok') as dispatch:
            result=tool_result.normalize(core._executar_uma_chamada('file_ops',args))
        self.assertTrue(result['ok']);dispatch.assert_called_once()
        core._confirm=lambda *_:False
        args={'action':'delete','path':str(self.root/'declined.txt')}
        core._run_recorded_tool('file_ops',args,lambda:core._executar_uma_chamada('file_ops',args))
        with patch.object(core,'_confirm',return_value=False) as confirmation, patch('App.verna_core.dispatch') as dispatch:
            result=tool_result.normalize(core._executar_uma_chamada('file_ops',args))
        self.assertEqual(result['status'],'declined');confirmation.assert_called_once();dispatch.assert_not_called()

    def test_file_read_recovers_after_repeated_missing_file_errors(self):
        core=VernaCore(None,persistir=False)
        path=self.root/'appeared.txt';args={'action':'read','path':str(path)}
        for _ in range(3):
            result=tool_result.normalize(core._run_recorded_tool('file_ops',args,lambda:core._executar_uma_chamada('file_ops',args)))
            self.assertFalse(result['ok'])
            self.assertNotEqual(result['status'],'blocked')
        path.write_text('now available',encoding='utf-8')
        result=tool_result.normalize(core._executar_uma_chamada('file_ops',args))
        self.assertTrue(result['ok'],result)
        self.assertIn('now available',str(result))

    def test_pruned_actions_remain_retrievable_only_in_own_conversation(self):
        first=action_log.begin('file_ops',{'path':'example'},7);action_log.finish(first,'actual output')
        other=action_log.begin('file_ops',{'path':'private'},8);action_log.finish(other,'other chat')
        control=execution_control.ExecutionControl();control.info={'conversation_id':7}
        with execution_control.scope(control):
            self.assertEqual(json.loads(action_history.run({'action_id':first}))['actions'][0]['result'],'actual output')
            self.assertEqual(json.loads(action_history.run({'action_id':other}))['actions'],[])
        core=VernaCore(None,persistir=False);core.max_historico_tokens=1500
        core.historico=[{'role':'system','content':'instructions'},{'role':'user','content':'old '*4000},{'role':'user','content':'current task'}]
        core._mensagem_tarefa=core.historico[-1]
        core._action_continuity.append({'id':first,'tool':'file_ops','status':'ok'})
        core._podar_historico();core._podar_historico()
        checkpoints=[m for m in core.historico if m.get('_continuity_context')]
        self.assertEqual(len(checkpoints),1);self.assertIn(str(first),checkpoints[0]['content'])
        self.assertIn(core._mensagem_tarefa,core.historico)

    def test_normal_chat_finishes_after_unverified_source_changes(self):
        path=self.root/'example.js';path.write_text('old',encoding='utf-8')
        core=VernaCore(None,persistir=False,confirm=lambda *_:True);core._project_folder=str(self.root)
        responses=[{'message':{'role':'assistant','content':'','tool_calls':[{'function':{'name':'file_ops','arguments':{'action':'edit','path':str(path),'find':'old','replacement':'new'}}}]}},
                   {'message':{'role':'assistant','content':'Done'}}]
        with patch.object(core,'_preparar_toolkit'),patch.object(core,'_consultar_com_recuperacao',side_effect=responses) as request:
            answer=core.enviar_mensagem('Change the script')
        self.assertEqual(answer,'Done')
        self.assertEqual(request.call_count,2)
        self.assertFalse(any(m.get('_completion_feedback') for m in core.historico))
        self.assertEqual(path.read_text(),'new')

    def test_failed_artifact_check_is_a_tool_error_not_a_runtime_crash(self):
        core=VernaCore(None,persistir=False);core._verification=VerificationState(self.root)
        answer=core._run_recorded_tool('verify_artifact',{'path':str(self.root/'absent.png')},
            lambda:verify_artifact.run({'path':str(self.root/'absent.png')}))
        self.assertFalse(tool_result.normalize(answer)['ok'])

    def test_recovered_mutation_clears_failure_on_same_target(self):
        core=VernaCore(None,persistir=False,confirm=lambda *_:True);core._project_folder=str(self.root)
        path=self.root/'state.txt';path.write_text('kept')  # an edit on a missing file changes nothing
        bad={'action':'edit','path':str(path),'find':'old','replacement':'new'}
        core._run_recorded_tool('file_ops',bad,lambda:core._executar_uma_chamada('file_ops',bad))
        self.assertTrue(core._failed_mutations)
        good={'action':'write','path':str(path),'text':'new','overwrite':True}
        core._run_recorded_tool('file_ops',good,lambda:core._executar_uma_chamada('file_ops',good))
        self.assertEqual(core._failed_mutations,{})

    def test_action_history_can_page_long_results_without_cross_chat_access(self):
        identity=action_log.begin('read_file',{},9);content='a'*12500+'specific tail';action_log.finish(identity,content)
        control=execution_control.ExecutionControl();control.info={'conversation_id':9}
        with execution_control.scope(control):
            first=json.loads(action_history.run({'action_id':identity}))['actions'][0]
            second=json.loads(action_history.run({'action_id':identity,'offset':first['next_offset']}))['actions'][0]
        self.assertEqual(first['result']+second['result'],content)

    def test_native_directory_access_through_actual_file_tool_with_confirmation(self):
        root=Path(__file__).resolve().parents[1]
        core=VernaCore(None,persistir=False,confirm=lambda *_:True)
        core._project_folder=str(self.root)
        self.assertIn(str(root),core.historico[0]['content'])
        for folder in (root,root/'App',root/'App/ui',root/'tools',root/'skills'):
            with self.subTest(folder=folder):
                with tempfile.NamedTemporaryFile(prefix='verna-access-probe-',suffix='.txt',dir=folder,delete=False) as file:
                    path=Path(file.name)
                self.assertTrue(path.resolve().is_relative_to(root))
                try:
                    write=tool_result.normalize(core._executar_uma_chamada('file_ops',{'action':'write','path':str(path),'text':'probe one','overwrite':True}))
                    self.assertTrue(write['ok'],write)
                    read=tool_result.normalize(core._executar_uma_chamada('file_ops',{'action':'read','path':str(path)}))
                    self.assertIn('probe one',str(read['data']))
                    edit=tool_result.normalize(core._executar_uma_chamada('file_ops',{'action':'edit','path':str(path),'find':'probe one','replacement':'probe two'}))
                    self.assertTrue(edit['ok'],edit);self.assertEqual(path.read_text(encoding='utf-8'),'probe two')
                finally:path.unlink(missing_ok=True)


if __name__=='__main__':unittest.main()

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())
