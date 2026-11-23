"""Persisted inspector data must remain scoped, factual and restart-safe."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from App.contextual_activity import snapshot
from App.workspace_features import WorkspaceFeatures
from tools import action_log, file_ops, tool_result, workspace_store


class ContextualActivityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        for target, value in [('tools.action_log.DB_PATH', root / 'actions.db'),
                              ('tools.workspace_store.DB_PATH', root / 'workspace.db')]:
            p = patch(target, value); p.start(); self.addCleanup(p.stop)

    def record(self, tool, args, result, cid=1, status=None):
        key = action_log.begin(tool, args, cid)
        action_log.finish(key, result, status=status)
        return key

    def test_bridge_restores_real_diffs_and_separates_preview_failure_and_read(self):
        self.record('file_ops', {'action':'read','path':'C:/private.txt'}, {'text':'secret'}, cid=2)
        self.record('file_ops', {'action':'read','path':'C:/project/read.txt'}, {'text':'not a change'})
        self.record('file_ops', {'action':'edit','path':'C:/project/code.py','dry_run':True},
                    {'diff':'@@ -1 +1 @@\n-old\n+new', 'dry_run':True, 'diff_truncated':True})
        self.record('write_file', {'path':'C:/project/failed.py','conteudo':'secret'}, 'Error: denied', status='error')
        bridge = WorkspaceFeatures()
        result = bridge.workspace('context_activity', {'conversation_id':1})
        self.assertTrue(result['ok'])
        changes = result['data']['changes']
        self.assertEqual(len(changes), 2)
        self.assertEqual(changes[0]['status'], 'error')
        self.assertIsNone(changes[0]['diff'])
        self.assertTrue(changes[1]['preview'])
        self.assertTrue(changes[1]['diff_truncated'])
        self.assertIn('+new', changes[1]['diff'])
        self.assertNotIn('private.txt', json.dumps(result))

    def test_plan_is_latest_recorded_plan_in_latest_task_only(self):
        self.record('update_plan', {}, {'recorded':True,'plan':[{'step':'Old task','status':'completed'}]})
        workspace_store.save('task', {'conversation_id':1,'started':10**12,'objective':'New task','status':'running'})
        self.assertIsNone(snapshot(1)['plan'])
        workspace_store.save('task', {'conversation_id':2,'started':10**13,'objective':'Other conversation'})
        latest = max((t for t in workspace_store.listing('task') if t['conversation_id'] == 1), key=lambda t:t['started'])
        workspace_store.update('task', latest['id'], {'started':0})
        self.record('update_plan', {}, {'recorded':True,'plan':[{'step':'Current step','status':'in_progress'}]})
        self.record('update_plan', {}, 'Error: invalid plan', status='error')
        data = snapshot(1)
        self.assertEqual(data['plan']['steps'][0]['step'], 'Current step')
        self.assertEqual(data['task']['objective'], 'New task')

    def test_browser_snapshots_include_stable_ids_and_close_observations(self):
        self.record('browser', {}, {'session':'a','url':'https://example.com','title':'Example',
                    'tabs':[{'tab':0,'tab_id':'stable','url':'https://example.com','active':True}], 'text':'not sent to inspector'})
        self.record('browser', {}, {'closed':'a'})
        self.record('browser', {}, {'session':'other','tabs':[]}, cid=2)
        data = snapshot(1)
        self.assertTrue(data['browsers'][0]['closed'])
        self.assertEqual(data['browsers'][1]['tabs'][0]['tab_id'], 'stable')
        self.assertNotIn('not sent to inspector', json.dumps(data))

    def test_plan_projects_task_verification_detail(self):
        task = workspace_store.save('task', {'conversation_id': 1, 'objective': 'Update file',
            'started': 1, 'status': 'incomplete', 'response_delivered': True, 'verification': 'unverified',
            'verification_detail': 'out.txt: the actual file must end with a newline.'})
        api = WorkspaceFeatures()
        result = api.workspace('context_activity', {'conversation_id': 1})
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['data']['task']['verification_detail'], task['verification_detail'])

    def test_runtime_envelopes_from_real_file_edit_and_plan_are_unwrapped(self):
        path = Path(action_log.DB_PATH).parent / 'code.py'
        path.write_text('old\n', encoding='utf-8')
        args = {'action':'edit','path':str(path),'find':'old','replacement':'new'}
        self.record('file_ops', args, tool_result.dumps(file_ops.run(args)))
        self.record('update_plan', {}, tool_result.dumps({'recorded':True,'plan':[{'step':'Edit code','status':'completed'}]}))
        self.record('browser', {}, tool_result.dumps({'session':'runtime','tabs':[{'tab':0,'tab_id':'p','url':'https://example.com','active':True}]}))
        result = snapshot(1)
        self.assertIn('+new', result['changes'][0]['diff'])
        self.assertEqual(result['plan']['steps'][0]['status'], 'completed')
        self.assertEqual(result['browsers'][0]['session'], 'runtime')
        self.assertEqual(path.read_text(), 'new\n')

    def test_pagination_does_not_drop_older_changes_and_redacts_results(self):
        first = self.record('write_file', {'path':'C:/old.txt'}, 'password=do-not-expose')
        for _ in range(100):
            self.record('file_ops', {'action':'read','path':'C:/read.txt'}, {})
        page = snapshot(1)
        self.assertEqual(page['changes'], [])
        older = snapshot(1, page['next_before'])
        self.assertEqual(older['changes'][0]['id'], first)
        self.assertNotIn('do-not-expose', older['changes'][0]['result'])
        self.assertIsNone(older['next_before'])

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
