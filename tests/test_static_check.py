"""static_check: ruff or ast receipt, registry wiring, and the evidence ledger counting it."""
import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from App.evidence import facts
from App.verna_core import VernaCore
from App.workspace_features import WorkspaceFeatures
from tools import action_log, registry, static_check, tool_result, workspace_store


class StaticCheck(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def run_check(self, **args):
        return json.loads(static_check.run({'project': str(self.root), **args}))

    def test_ast_mode_reports_syntax_errors(self):
        (self.root / 'bad.py').write_text('def f(:\n', encoding='utf-8')
        out = self.run_check(mode='ast')
        self.assertFalse(out['passed'])
        self.assertEqual(out['mode'], 'ast')
        self.assertEqual(out['errors'][0]['code'], 'syntax')
        receipt = static_check.take_receipt(out['receipt_id'])
        self.assertEqual(receipt['snapshot'][str(self.root / 'bad.py')],
                         hashlib.sha256((self.root / 'bad.py').read_bytes()).hexdigest())
        self.assertIsNone(static_check.take_receipt('unknown'))

    def test_ast_mode_passes_on_clean_source(self):
        (self.root / 'good.py').write_text('def f():\n    return 1\n', encoding='utf-8')
        self.assertTrue(self.run_check(mode='ast')['passed'])

    def test_ruff_mode_reports_lint_problems(self):
        (self.root / 'unused.py').write_text('import os\nx = 1\n', encoding='utf-8')
        out = self.run_check(mode='ruff')
        self.assertFalse(out['passed'])
        self.assertEqual(out['mode'], 'ruff')
        self.assertTrue(any(item['code'] == 'F401' for item in out['errors']))

    def test_registry_registers_the_tool(self):
        registry._discover(use_cache=False)
        names = {item['function']['name'] for item in registry.TOOLS}
        self.assertIn('static_check', names)

    def test_ledger_counts_a_static_check_as_a_check(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        project = Path(temp.name)
        for target, value in [('tools.action_log.DB_PATH', project / 'actions.db'),
                              ('tools.workspace_store.DB_PATH', project / 'workspace.db'),
                              ('tools.write_file.RAIZ_PADRAO', str(project))]:
            override = patch(target, value)
            override.start()
            self.addCleanup(override.stop)
        core = VernaCore(9, persistir=False, confirm=lambda *_: True)
        core._project_folder = str(project)
        core._desktop_task_id = workspace_store.save('task', {'conversation_id': 9, 'objective': 'static',
                                                              'started': time.time(), 'status': 'running'})['id']
        write = {'action': 'write', 'path': str(project / 'a.py'), 'text': 'x = 1\n'}
        core._run_recorded_tool('file_ops', write, lambda: core._executar_uma_chamada('file_ops', write))
        args = {'project': str(project)}
        result = core._run_recorded_tool('static_check', args, lambda: core._executar_uma_chamada('static_check', args))
        self.assertTrue(tool_result.normalize(result)['ok'], result)
        self.assertTrue(tool_result.normalize(result)['data']['passed'])
        ledger = facts(core)['ledger']
        checks = [check for check in ledger['checks'] if check['kind'] == 'static']
        self.assertEqual(len(checks), 1)
        self.assertTrue(checks[0]['passed'] and checks[0]['current'])


class StaticCheckNeedsNoRunPermission(unittest.TestCase):
    def test_only_read_capability_required(self):
        from tools.capabilities import required
        self.assertEqual(required('static_check', {'project': '.'}), frozenset({'read'}))
