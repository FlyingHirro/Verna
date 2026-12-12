"""Night-shift keeps the kept-task baseline and reports rounds and tool failures."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from App import night_shift


class NightShiftMetrics(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        repo = self.root / 'repo'
        repo.mkdir()
        (repo / 'a.txt').write_text('content\n', encoding='utf-8')
        for argv in [['git', 'init', '-q', str(repo)],
                    ['git', '-C', str(repo), 'add', 'a.txt'],
                    ['git', '-C', str(repo), '-c', 'user.email=t@t', '-c', 'user.name=t', 'commit', '-m', 'x']]:
            subprocess.run(argv, capture_output=True, timeout=30, check=True)
        head = subprocess.run(['git', '-C', str(repo), 'rev-parse', 'HEAD'],
                              capture_output=True, text=True, timeout=30, check=True).stdout.strip()
        case = {'id': 'c1', 'kept': 'task-1', 'request': 'Make a.txt say content',
                'repo': str(repo), 'folder': str(repo), 'subfolder': '', 'commit': head, 'head': head,
                'start_commit_reliable': True, 'files_changed': ['a.txt'],
                'baseline': {'commands': 7, 'failed_commands': 1, 'files_changed': 1},
                'grader': {'command': 'python -c "pass"', 'hashes': {'a.txt': night_shift.file_hash(repo / 'a.txt')}}}
        target = night_shift.replays_dir(self.root) / 'cases' / 'c1'
        target.mkdir(parents=True)
        (target / 'case.json').write_text(json.dumps(case), encoding='utf-8')
        self.case = case

    def test_replay_reports_rounds_failures_and_the_baseline(self):
        captured = []
        report = night_shift.run_replay(root=self.root,
                                        runner=lambda case, folder, timeout: {'rounds': 3,
                                                                              'output_tokens': 12,
                                                                              'tool_failures': 2,
                                                                              'status': 'completed'},
                                        out=captured.append, timeout=30)
        self.assertEqual(report['summary']['rounds'], 3)
        self.assertEqual(report['summary']['tool_failures'], 2)
        # The stub exits zero but the worktree already matched and no tests ran.
        self.assertEqual(report['summary']['passed'], 0)
        self.assertEqual(report['summary']['inconclusive'], 1)
        row = report['cases'][0]
        self.assertEqual(row['baseline']['commands'], 7)
        self.assertTrue(row['same_files'])
        self.assertIn('kept task: 7 commands', ''.join(captured))
        self.assertIn('2 tool failures', ''.join(captured))

    def test_kept_cases_store_the_baseline(self):
        self.assertEqual(self.case['baseline']['commands'], 7)
        self.assertEqual(night_shift.load_cases(self.root)[0]['baseline'], self.case['baseline'])
