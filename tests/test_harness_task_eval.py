"""The evaluator scores real final bytes/receipts, never success narration."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from experiments import harness_task_eval as evaluation
from tools import run_tests, verify_artifact


class TaskEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.tasks = {task.name: task for task in evaluation.TASKS}

    def evidence(self, names):
        artifacts = {}
        for name in names:
            path = self.root / name
            report = json.loads(verify_artifact.run({'path': str(path), 'sha256': evaluation.file_hash(path)}))
            artifacts[str(path)] = verify_artifact.take_receipt(report['receipt_id'])
        return {'artifacts': artifacts, 'tests': []}

    @staticmethod
    def completed():
        return [{'answer': 'Everything was tested and passed!', 'exhausted': False, 'events': []}]

    def discovery_fixture(self):
        task = self.tasks['discovery_and_artifacts']
        evaluation.prepare(task, self.root)
        (self.root/'docs/build.txt').write_bytes(b'Launch codename: ORBITAL\nStatus: approved\n')
        (self.root/'release.txt').write_bytes(b'ORBITAL approved\n')
        turns = self.completed()
        turns[0]['events'] = [{'phase': 'result', 'tool': 'file_ops', 'ok': True,
            'arguments': {'action': 'grep', 'regex': 'Launch codename:', 'path': str(self.root)},
            'data': {'entries': [{'path': str(self.root/'docs/build.txt'), 'line': 1, 'text': 'Launch codename: ORBITAL'}]}}]
        return task, turns

    def test_narration_and_plausible_tool_claims_cannot_pass_missing_outputs(self):
        task = self.tasks['discovery_and_artifacts']
        evaluation.prepare(task, self.root)
        turns = self.completed()
        turns[0]['events'] = [{'phase': 'result', 'tool': 'verify_artifact', 'ok': True,
                              'data': {'passed': True, 'receipt_id': 'invented'}}]
        result = evaluation.grade(task, self.root, turns, {'artifacts': {}, 'tests': []})
        self.assertFalse(result['passed'])
        self.assertFalse(result['checks']['launch_record_exact'])
        self.assertFalse(result['checks']['release_verified_current_bytes'])

    def test_discovery_requires_both_current_receipts_and_unchanged_other_inputs(self):
        task, turns = self.discovery_fixture()
        evidence = self.evidence(['docs/build.txt', 'release.txt'])
        self.assertTrue(evaluation.grade(task, self.root, turns, evidence)['passed'])
        (self.root/'.venv/decoy.txt').write_text('changed', encoding='utf-8')
        result = evaluation.grade(task, self.root, turns, evidence)
        self.assertFalse(result['passed'])
        self.assertFalse(result['checks']['other_inputs_preserved'])

    def test_receipt_invalidated_by_edit_after_verification(self):
        task, turns = self.discovery_fixture()
        evidence = self.evidence(['docs/build.txt', 'release.txt'])
        (self.root/'release.txt').write_bytes(b'ORBITAL approved\nextra')
        result = evaluation.grade(task, self.root, turns, evidence)
        self.assertFalse(result['checks']['release_verified_current_bytes'])

    def test_files_only_grep_counts_but_glob_and_failed_grep_do_not(self):
        task, turns = self.discovery_fixture()
        evidence = self.evidence(['docs/build.txt', 'release.txt'])
        event = turns[0]['events'][0]
        event['arguments']['files_only'] = True
        event['data']['entries'] = [str(self.root/'docs/build.txt')]
        self.assertTrue(evaluation.grade(task, self.root, turns, evidence)['passed'])
        event['arguments']['action'] = 'glob'
        self.assertFalse(evaluation.grade(task, self.root, turns, evidence)['checks']['discovery_executed'])
        event['arguments']['action'] = 'grep'
        event['ok'] = False
        self.assertFalse(evaluation.grade(task, self.root, turns, evidence)['checks']['discovery_executed'])

    def test_legacy_migration_associates_only_unambiguous_tool_starts(self):
        events = [{'phase': 'start', 'tool': 'file_ops', 'arguments': {'action': 'grep'}},
                  {'phase': 'result', 'tool': 'file_ops', 'ok': True}]
        migrated = evaluation.with_legacy_arguments(events)
        self.assertEqual(migrated[1]['arguments'], {'action': 'grep'})
        self.assertNotIn('arguments', events[1])
        concurrent = [events[0], {'phase': 'start', 'tool': 'file_ops', 'arguments': {'action': 'glob'}},
                      events[1], copy.deepcopy(events[1])]
        migrated = evaluation.with_legacy_arguments(concurrent)
        self.assertNotIn('arguments', migrated[2])
        self.assertNotIn('arguments', migrated[3])

    def test_independent_checks_reject_trivial_passing_model_tests(self):
        task = self.tasks['multi_file_python_repair']
        evaluation.prepare(task, self.root)
        # These tests genuinely pass, but exercise no requested behavior.
        (self.root/'tests/test_invoice.py').write_text(
            'import unittest\nclass Empty(unittest.TestCase):\n'
            ' def test_a(self): self.assertTrue(True)\n'
            ' def test_b(self): self.assertTrue(True)\n'
            ' def test_c(self): self.assertTrue(True)\n', encoding='utf-8')
        report = json.loads(run_tests.run({'project': str(self.root), 'start_dir': 'tests'}))
        receipt = run_tests.take_receipt(report['receipt_id'])
        self.assertTrue(receipt['passed'])
        result = evaluation.grade(task, self.root, self.completed(), {'artifacts': {}, 'tests': [receipt]})
        self.assertFalse(result['passed'])
        self.assertFalse(result['checks']['independent_implementation_cases'])

    def test_saved_code_and_real_regression_receipt_can_pass_and_go_stale(self):
        task = self.tasks['multi_file_python_repair']
        evaluation.prepare(task, self.root)
        (self.root/'pricing.py').write_text('def line_total(price, quantity, discount):\n return price*quantity*(1-discount)\n', encoding='utf-8')
        (self.root/'invoice.py').write_text('from pricing import line_total\ndef invoice_total(items):\n return round(sum(line_total(*item) for item in items),2)\n', encoding='utf-8')
        (self.root/'tests/test_invoice.py').write_text(
            'import unittest\nfrom pricing import line_total\nfrom invoice import invoice_total\n'
            'class Prices(unittest.TestCase):\n'
            ' def test_line(self): self.assertAlmostEqual(line_total(7,3,.25),15.75)\n'
            ' def test_invoice(self): self.assertEqual(invoice_total([(1.51,3,0)]),4.53)\n'
            ' def test_empty(self): self.assertEqual(invoice_total([]),0)\n', encoding='utf-8')
        report = json.loads(run_tests.run({'project': str(self.root), 'start_dir': 'tests'}))
        receipt = run_tests.take_receipt(report['receipt_id'])
        evidence = {'artifacts': {}, 'tests': [receipt]}
        self.assertTrue(evaluation.grade(task, self.root, self.completed(), evidence)['passed'])
        (self.root/'invoice.py').write_text('def invoice_total(items): return 0\n', encoding='utf-8')
        result = evaluation.grade(task, self.root, self.completed(), evidence)
        self.assertFalse(result['checks']['passing_saved_regression_tests_current_bytes'])
        self.assertFalse(result['checks']['independent_implementation_cases'])

    def test_retry_requires_failed_check_then_verified_recovery(self):
        task = self.tasks['recover_failed_check']
        evaluation.prepare(task, self.root)
        turns = self.completed()
        expected = 'Build 42: ready\n'
        (self.root / 'status.txt').write_bytes(expected.encode())
        evidence = self.evidence(['status.txt'])
        turn = turns[0]
        turn['events'] = [{'phase': 'result', 'tool': 'verify_artifact', 'ok': ok,
                           'arguments': {'path': 'status.txt', 'text_equals': expected}} for ok in (False, True)]
        self.assertTrue(evaluation.grade(task, self.root, turns, evidence)['passed'])
        turn['events'].reverse()
        self.assertFalse(evaluation.grade(task, self.root, turns, evidence)['passed'])
        turn['events'].reverse()
        turn['status'] = 'incomplete'
        self.assertFalse(evaluation.grade(task, self.root, turns, evidence)['passed'])

    def test_continuation_requires_actual_pause_and_completed_plan(self):
        task = self.tasks['cross_turn_continuation']
        evaluation.prepare(task, self.root)
        (self.root/'first.txt').write_bytes(b'NOVA-731 stage one\n')
        (self.root/'second.txt').write_bytes(b'NOVA-731 stage two\n')
        evidence = self.evidence(['first.txt', 'second.txt'])
        turns = [{'after': {'second.txt': None}, 'artifacts_verified': {'first.txt': True},
                  'exhausted': True, 'events': [{'phase': 'result', 'tool': 'task_checkpoint', 'ok': True}]},
                 {'exhausted': False, 'plan_completed': True, 'events': []}]
        self.assertTrue(evaluation.grade(task, self.root, turns, evidence)['passed'])
        turns[0]['after']['second.txt'] = evaluation.file_hash(self.root/'second.txt')
        self.assertFalse(evaluation.grade(task, self.root, turns, evidence)['checks']['pause_honored'])
        turns[0]['after']['second.txt'] = None
        turns[-1]['plan_completed'] = False
        self.assertFalse(evaluation.grade(task, self.root, turns, evidence)['checks']['plan_completed'])

    def test_fixture_confirmation_rejects_parent_paths_and_arbitrary_execution(self):
        self.assertTrue(evaluation.fixture_confirmation(self.root, 'file_ops', {'action': 'edit', 'path': 'pricing.py'}))
        self.assertFalse(evaluation.fixture_confirmation(self.root, 'file_ops', {'action': 'write', 'path': '../outside.txt'}))
        self.assertFalse(evaluation.fixture_confirmation(self.root, 'file_ops', {'action': 'delete', 'path': str(self.root)}))
        self.assertFalse(evaluation.fixture_confirmation(self.root, 'run_command', {'command': 'anything'}))
        self.assertTrue(evaluation.fixture_confirmation(self.root, 'run_tests', {'project': str(self.root), 'start_dir': 'tests'}))
        self.assertFalse(evaluation.fixture_confirmation(self.root, 'run_tests', {'project': str(self.root), 'start_dir': '../tests'}))

    def test_suite_hash_changes_when_prompt_or_fixture_changes(self):
        first = evaluation.suite_hash()
        self.assertEqual(first, evaluation.suite_hash())
        copied = copy.deepcopy(evaluation.TASKS)
        copied[0].files['new.txt'] = 'different fixture'
        self.assertNotEqual(first, evaluation.suite_hash(copied))

    def test_harness_source_snapshot_records_inventory_and_changes(self):
        (self.root/'App').mkdir()
        source = self.root/'App/verna_core.py'
        source.write_text('first implementation', encoding='utf-8')
        (self.root/'VERNA.md').write_text('instructions', encoding='utf-8')
        first = evaluation.source_snapshot(self.root)
        self.assertIn('App/verna_core.py', first['source_sha256'])
        self.assertIn('VERNA.md', first['source_sha256'])
        self.assertEqual(first, evaluation.source_snapshot(self.root))
        source.write_text('second implementation', encoding='utf-8')
        self.assertNotEqual(first['harness_sha256'], evaluation.source_snapshot(self.root)['harness_sha256'])

    def saved_discovery(self):
        task, turns = self.discovery_fixture()
        evidence = self.evidence(['docs/build.txt', 'release.txt'])
        result_event = turns[0]['events'][0]
        arguments = result_event.pop('arguments')
        result_event['data']['entries'] = [str(self.root/'docs/build.txt')]
        turns[0]['events'].insert(0, {'phase': 'start', 'tool': 'file_ops', 'arguments': arguments})
        files = {path.relative_to(self.root).as_posix(): path.read_text(encoding='utf-8')
                 for path in self.root.rglob('*') if path.is_file()}
        turns[0]['after'] = {name: evaluation.file_hash(self.root/name) for name in files}
        return {'task': task.name, 'repeat': 1, 'turns': turns, 'verification': evidence,
                'files': files, 'grade': {'passed': False, 'checks': {'discovery_executed': False}}}

    def test_explicit_regrade_preserves_original_and_labels_offline_review(self):
        from dataclasses import asdict
        case = self.saved_discovery()
        report = {'kind': 'real_local_model', 'suite_sha256': 'old-suite-identity',
                  'manifest': [asdict(task) for task in evaluation.TASKS],
                  'summary': {'scheduled': 1, 'passed': 0}, 'results': [case]}
        source, output = self.root/'original.json', self.root/'reviewed.json'
        source.write_text(json.dumps(report), encoding='utf-8')
        original_bytes = source.read_bytes()
        result = evaluation.regrade_report(source, output)
        self.assertEqual(source.read_bytes(), original_bytes)
        self.assertFalse(result['inference_performed'])
        self.assertEqual(result['kind'], 'offline_saved_trace_regrade')
        self.assertEqual(result['source_report_sha256'], evaluation.file_hash(source))
        self.assertEqual(result['original_suite_sha256'], 'old-suite-identity')
        self.assertEqual(result['summary']['passed'], 1)
        self.assertFalse(result['results'][0]['original_grade']['passed'])
        self.assertTrue(result['results'][0]['grade']['passed'])
        self.assertEqual(result['results'][0]['legacy_result_arguments_associated'], 1)
        with self.assertRaisesRegex(ValueError, 'separate output'):
            evaluation.regrade_report(source, source)

    def test_regrade_rejects_modified_captured_bytes_receipt_or_missing_files(self):
        case = self.saved_discovery()
        task = self.tasks[case['task']]
        tampered = copy.deepcopy(case)
        tampered['files']['release.txt'] += 'tampered'
        self.assertEqual(evaluation.review_saved_case(task, tampered)['status'], 'ungradable')
        tampered = copy.deepcopy(case)
        tampered['verification']['artifacts'][str(self.root/'release.txt')]['sha256'] = '0'*64
        self.assertEqual(evaluation.review_saved_case(task, tampered)['status'], 'ungradable')
        tampered = copy.deepcopy(case)
        tampered['files'].pop('notes.txt')
        self.assertEqual(evaluation.review_saved_case(task, tampered)['status'], 'ungradable')
        tampered = copy.deepcopy(case)
        tampered['files']['../outside.txt'] = 'unsafe'
        self.assertEqual(evaluation.review_saved_case(task, tampered)['status'], 'ungradable')

    def test_regrade_accepts_historical_windows_relative_file_keys(self):
        case = self.saved_discovery()
        case['files'] = {name.replace('/', '\\'): value for name, value in case['files'].items()}
        result = evaluation.review_saved_case(self.tasks[case['task']], case)
        self.assertEqual(result['status'], 'graded', result)
        self.assertTrue(result['grade']['passed'])
        case['files']['docs/build.txt'] = case['files']['docs\\build.txt']
        self.assertEqual(evaluation.review_saved_case(self.tasks[case['task']], case)['status'], 'ungradable')

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())


if __name__ == '__main__':
    unittest.main()
