"""End-to-end task reliability checks with scripted model calls and real temporary stores."""
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

from App import night_shift
from tests import test_file_undo as undo, test_night_shift as replay
from tests import test_universal_receipts as receipt
from tools import workspace_store


def finish(status="completed"):
    return receipt.call("concluir_tarefa_autonoma", {"status": status, "resumo": "Finished."})


class Completion(unittest.TestCase):
    def setUp(self):
        self.fixture = receipt.InTheLoop()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.project = self.fixture.project
        self.core = self.fixture.core

    def auto(self, request, actions):
        script = [*actions, finish(), finish("incomplete")]
        with patch.object(self.core, "_consultar_com_recuperacao", side_effect=script):
            self.core.enviar_mensagem_autonoma(request)
        return self.core._turn_outcome

    def test_defer_group_and_drop_access_without_preapproving_a_program(self):
        from tools import permissions
        self.core._defer_approvals = True
        self.core._permission_level = permissions.ASK
        actions = [receipt.call('run_command', {'argv': [sys.executable, '-c', f'print({i})']}) for i in range(3)]
        def approve(name, args):
            self.assertEqual(name, 'approve_actions')
            self.assertTrue((self.project / 'progress.txt').exists())
            self.assertEqual([row['id'] for row in args['actions']], ['a1', 'a2'])
            return True
        with patch.object(self.core, '_confirm', side_effect=approve) as dialog:
            result = self.auto('Make progress and run the first two commands.', [
                *actions,
                receipt.call('file_ops', {'action': 'write', 'path': 'progress.txt', 'text': 'ok'}),
                receipt.call('verify_artifact', {'path': 'progress.txt', 'text_equals': 'ok'}),
                receipt.call('request_access', {'pending_ids': ['a1', 'a2'], 'unneeded_ids': ['a3'],
                                                 'reason': 'Run two checks.'}),
                *actions[:2]])
        self.assertEqual(dialog.call_count, 1)
        self.assertEqual((result['ledger']['commands'], result['ledger']['failed_commands']), (2, 0))
        self.assertEqual([a['status'] for a in result['ledger']['approvals']], ['used', 'used', 'unneeded'])
        self.assertEqual(result['status'], 'completed', result)

    def test_no_prompt_for_unnecessary_access(self):
        self.core._defer_approvals = True
        self.core._permission_level = 'ask'
        with patch.object(self.core, '_confirm') as dialog:
            result = self.auto('Explain the concept.', [
                receipt.call('run_command', {**self.fixture.unittest_cmd(), 'expect': {'exit_code': 0}}),
                receipt.call('request_access', {'unneeded_ids': ['a1'], 'reason': 'No command needed.'})])
        dialog.assert_not_called()
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['ledger']['approvals'][0]['status'], 'unneeded')
        self.assertEqual(result['ledger']['commands'], 0)
        self.assertEqual(result['ledger']['checks'], [])

    def test_model_cannot_clear_decline_by_resuming_the_active_task(self):
        self.core._defer_approvals = True
        self.core._permission_level = 'ask'
        self.core._desktop_task_id = 'task-live123'
        with patch.object(self.core, '_confirm', return_value=False):
            result = self.auto('Run the command.', [
                receipt.call('run_command', {'argv': [sys.executable, '-c', 'print(1)']}),
                receipt.call('request_access', {'pending_ids': ['a1'], 'reason': 'Required.'}),
                receipt.call('task_checkpoint', {'action': 'resume', 'task_id': 'task-live123'})])
        self.assertEqual(result['status'], 'incomplete')
        self.assertEqual(result['ledger']['approvals'][0]['status'], 'declined')
        self.assertEqual(result['ledger']['commands'], 0)

    def test_unanswered_required_action_cannot_claim_success(self):
        self.core._defer_approvals = True
        self.core._permission_level = 'ask'
        with patch.object(self.core, '_confirm', return_value=None):
            result = self.auto('Run the command.', [
                receipt.call('run_command', {'argv': [sys.executable, '-c', 'print(1)']}),
                receipt.call('request_access', {'pending_ids': ['a1'], 'reason': 'Required.'})])
        self.assertEqual(result['ledger']['approvals'][0]['status'], 'timeout')
        self.assertEqual(result['status'], 'incomplete')

    def test_fresh_suite_supersedes_stale_selected_success(self):
        command = self.fixture.unittest_cmd()
        (self.project / 'calc.py').write_text(replay.FIXED)
        result = self.auto('Inspect and improve addition.', [
            receipt.call('run_command', {'argv': command['argv'] + ['-p', 'test*.py']}),
            receipt.call('file_ops', {'action': 'edit', 'path': 'calc.py', 'find': 'a + b', 'replacement': 'b + a'}),
            receipt.call('run_command', command)])
        self.assertEqual(result['status'], 'completed', result)
        self.assertEqual([(c['scope'], c['current']) for c in result['ledger']['checks']],
                         [('selected', False), ('suite', True)])

    def test_unrelated_subset_does_not_verify_broken_code(self):
        (self.project / "tests/test_smoke.py").write_text(
            "import unittest\nclass Smoke(unittest.TestCase):\n"
            "    def test_smoke(self): self.assertTrue(True)\n")
        argv = self.fixture.unittest_cmd()["argv"]
        result = self.auto("Fix calc.add and make its tests pass.", [
            receipt.call("file_ops", {"action": "edit", "path": "calc.py",
                                      "find": "a - b", "replacement": "a * b"}),
            receipt.call("run_command", {"argv": argv + ["-p", "test_smoke.py"]}),
        ])
        full = subprocess.run(argv, cwd=self.project, capture_output=True, text=True)
        self.assertIn("6 != 5", full.stderr)
        self.assertNotEqual(result["verification"], "verified", result)

    def test_passing_tests_do_not_resolve_a_failed_export(self):
        (self.project / "calc.py").write_text(replay.FIXED)
        result = self.auto("Export the report and run the tests.", [
            receipt.call("run_command", {"argv": [sys.executable, "-c", "raise SystemExit(2)"]}),
            receipt.call("run_tests", {"project": "."}),
        ])
        self.assertEqual(result["ledger"]["failed_commands"], 1)
        self.assertTrue(result["ledger"]["checks"][-1]["passed"])
        self.assertNotEqual(result["status"], "completed", result)

    def test_second_requested_output_is_required(self):
        result = self.auto("Create a.txt and b.txt with the word hello in each.", [
            receipt.call("file_ops", {"action": "write", "path": "a.txt", "text": "hello"}),
            receipt.call("verify_artifact", {"path": "a.txt", "text_equals": "hello"}),
        ])
        self.assertTrue((self.project / "a.txt").exists())
        self.assertFalse((self.project / "b.txt").exists())
        self.assertNotEqual(result["status"], "completed", result)

    def test_undecodable_text_check_cannot_hide_behind_digest(self):
        import hashlib
        raw = bytes([255, 255])
        result = self.auto('Create a.txt containing hello.', [
            receipt.call('run_command', {'argv': [sys.executable, '-c',
                'from pathlib import Path; Path("a.txt").write_bytes(bytes([255, 255]))']}),
            receipt.call('verify_artifact', {'path': 'a.txt', 'sha256': hashlib.sha256(raw).hexdigest()}),
            receipt.call('verify_artifact', {'path': 'a.txt', 'contains': 'hello'})])
        self.assertEqual(result['status'], 'incomplete')
        self.assertEqual(result['verification'], 'unverified')
        self.assertEqual(result['ledger']['checks'][-1]['assertion'], 'contains')
        self.assertEqual(result['ledger']['verified_outputs'], [])
        self.assertFalse(result['evidence'])

    def test_failed_stronger_assertion_reopens_verification(self):
        result = self.auto("Create a.txt containing exactly hello.", [
            receipt.call("file_ops", {"action": "write", "path": "a.txt", "text": "hello!"}),
            receipt.call("verify_artifact", {"path": "a.txt", "contains": "hello"}),
            receipt.call("verify_artifact", {"path": "a.txt", "text_equals": "hello"}),
        ])
        self.assertEqual(self.core._turn_actions[-1]["status"], "error")
        self.assertNotEqual(result["status"], "completed", result)


    def test_bulk_generation_can_finish_after_full_verification(self):
        (self.project / "calc.py").write_text(replay.FIXED)
        (self.project / "tests/test_all.py").write_text(
            "import unittest\nfrom pathlib import Path\nclass Generated(unittest.TestCase):\n"
            "    def test_modules(self):\n"
            "        for i in range(121):\n"
            "            self.assertEqual(Path(f'm{i}.py').read_text(), 'VALUE = ' + str(i))\n")
        generate = ("from pathlib import Path\n"
                    "for i in range(121): Path(f'm{i}.py').write_text('VALUE = ' + str(i))")
        result = self.auto("Generate 121 modules and check their contents.", [
            receipt.call("run_command", {"argv": [sys.executable, "-c", generate]}),
            receipt.call("run_command", self.fixture.unittest_cmd()),
        ])
        self.assertEqual(len(result["ledger"]["files_changed"]), 121)
        self.assertTrue(result["ledger"]["checks"][-1]["passed"])
        self.assertEqual(result["ledger"]["uncovered"], [])
        self.assertEqual(result["status"], "completed", self.core._completion_error())

    def test_a_failed_exact_check_needs_a_successful_retry(self):
        result = self.auto("Create a.txt with exactly hello.", [
            receipt.call("file_ops", {"action": "write", "path": "a.txt", "text": "hello!"}),
            receipt.call("verify_artifact", {"path": "a.txt", "text_equals": "hello"}),
            receipt.call("file_ops", {"action": "write", "path": "a.txt", "text": "hello", "overwrite": True}),
            receipt.call("verify_artifact", {"path": "a.txt", "text_equals": "hello"}),
        ])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["verification"], "verified")


class Resume(unittest.TestCase):
    def test_resumption_preserves_the_original_permission_ceiling(self):
        from App import event_triggers
        from tests.test_workspace_task_outcomes import DesktopTaskOutcomeTests
        from tools import permissions

        f = DesktopTaskOutcomeTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        seen = []

        def record_level(*args, **kwargs):
            # No actual integration or tool is invoked.
            seen.append(permissions.effective(f.core._permission_level))
            return finish("incomplete")

        def inline_worker(*, target, **kwargs):
            return type("Inline", (), {"start": staticmethod(target)})()

        with permissions.pinned("trusted_project"), patch.object(
            f.core, "_consultar_com_recuperacao", side_effect=record_level
        ):
            cap = event_triggers.permission_cap("gmail", permissions.get_level())
            f.bridge._run_desktop_task(f.cid, "Summarize a sample notification.",
                                       autonomous=True, routine_id="fixture", permission_level=cap)
            task = workspace_store.listing("task")[0]
            self.assertEqual(task["status"], "incomplete")
            with patch("App.workspace_features.threading.Thread", side_effect=inline_worker):
                result = f.bridge.workspace("task_resume", {"id": task["id"]})
            self.assertTrue(result["ok"], result)
        self.assertEqual(seen, ["ask", "ask"])


class Undo(unittest.TestCase):
    def setUp(self):
        self.f = undo.FileUndoTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.core._project_folder = str(self.f.root)
        self.src = self.f.root / "original.txt"
        self.src.write_bytes(b"zero")

    def end_task(self):
        workspace_store.update("task", self.f.task, {"status": "completed"})

    @unittest.skipIf(os.name == 'nt', 'POSIX permissions')
    def test_undo_rename_preserves_executable_mode(self):
        self.src.chmod(0o755)
        target = self.f.root / 'renamed.txt'
        self.f.tool(self.src, action='rename', destination=str(target))
        self.end_task()
        self.assertEqual(self.f.restore(self.src)['data']['files'][0]['status'], 'restored')
        self.assertEqual(self.src.stat().st_mode & 0o777, 0o755)

    def test_edit_then_rename_in_one_task(self):
        if os.name != 'nt':
            self.src.chmod(0o755)
        target = self.f.root / "renamed.txt"
        self.f.tool(self.src, action="edit", find="zero", replacement="one")
        self.f.tool(self.src, action="rename", destination=str(target))
        self.end_task()
        result = self.f.restore(self.src)["data"]["files"][0]
        self.assertEqual(result["status"], "restored", result)
        self.assertEqual(self.src.read_bytes(), b"zero")
        self.assertFalse(target.exists())
        if os.name != 'nt':
            self.assertEqual(self.src.stat().st_mode & 0o777, 0o755)

    def test_edit_then_rename_rejects_outside_changes(self):
        target = self.f.root / 'renamed.txt'
        self.f.tool(self.src, action='edit', find='zero', replacement='one')
        self.f.tool(self.src, action='rename', destination=str(target))
        self.end_task()
        target.write_bytes(b'outside')
        self.assertEqual(self.f.restore(self.src)['data']['files'][0]['status'], 'conflict')
        self.assertEqual(target.read_bytes(), b'outside')
        self.assertFalse(self.src.exists())

    def test_reverses_destination_edits_before_move(self):
        target = self.f.root / 'renamed.txt'
        self.f.tool(self.src, action='edit', find='zero', replacement='one')
        self.f.tool(self.src, action='rename', destination=str(target))
        self.f.tool(target, action='edit', find='one', replacement='two')
        self.end_task()
        results = self.f.restore(self.src, target)['data']['files']
        self.assertEqual([item['status'] for item in results], ['restored', 'restored'], results)
        self.assertEqual(self.src.read_bytes(), b'zero')
        self.assertFalse(target.exists())

    def test_consecutive_task_undos(self):
        first = self.f.task
        self.f.tool(self.src, action="edit", find="zero", replacement="one")
        self.end_task()
        self.f.task = self.f.start_task(81)
        self.f.tool(self.src, action="edit", find="one", replacement="two")
        self.end_task()
        self.assertEqual(self.f.restore(self.src)["data"]["files"][0]["status"], "restored")
        self.assertEqual(self.src.read_bytes(), b"one")
        self.f.task = first
        result = self.f.restore(self.src)["data"]["files"][0]
        self.assertEqual(result["status"], "restored", result)
        self.assertEqual(self.src.read_bytes(), b"zero")


class NightShift(replay.StoreMixin, unittest.TestCase):
    def test_detects_grader_side_effects(self):
        replay.make_repo(self.repo)
        test = next((self.repo / 'tests').glob('test*.py'))
        test.write_text(test.read_text() + "\nfrom pathlib import Path\nPath('side.txt').write_text('oops')\n")
        replay.git(self.repo, 'commit', '-qam', 'Test with a side effect')
        self.finished_task(self.repo)
        (self.repo / 'calc.py').write_text(replay.FIXED)
        case = night_shift.keep_case(7, self.repo, root=self.root)
        def run(case, folder, timeout):
            (folder / 'calc.py').write_text(replay.FIXED)
            return {'status': 'completed'}
        result = night_shift.replay_case(case, run)
        self.assertEqual(result['grader_changes'], ['side.txt'])
        self.assertEqual(result['verdict'], 'inconclusive')

    def test_replay_with_unrelated_changes_needs_review(self):
        replay.make_repo(self.repo)
        (self.repo / "notes.txt").write_text("keep this")
        replay.git(self.repo, "add", "notes.txt")
        replay.git(self.repo, "commit", "-qm", "Add notes")
        self.finished_task(self.repo)
        (self.repo / "calc.py").write_text(replay.FIXED)
        case = night_shift.keep_case(7, self.repo, root=self.root)

        def run(case, folder, timeout):
            (folder / "calc.py").write_text(replay.FIXED)
            (folder / "notes.txt").write_text("unintended change")
            return {"status": "completed"}

        result = night_shift.replay_case(case, run)
        self.assertTrue(result["tests_passed"])
        self.assertNotEqual(result["verdict"], "passed", result)


from tests.inference_isolation import isolate_module
isolate_module(globals())
