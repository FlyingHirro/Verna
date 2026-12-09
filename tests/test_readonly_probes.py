"""argv-only read-only probes: allowed inside a read-only scope, everything else still refused."""
import unittest

from App.explore_agent import CHILD_TOOLS
from tools import capabilities, execution_control, permissions


def read_scope(probes=False):
    control = execution_control.ExecutionControl()
    control.allowed_capabilities = frozenset({'read'})
    control.readonly_commands = probes
    return control


class ReadonlyProbes(unittest.TestCase):
    def test_git_probe_passes_a_read_only_scope(self):
        with execution_control.scope(read_scope(True)):
            capabilities.check('run_command', {'argv': ['git', 'log', '--oneline']})
            capabilities.check('run_command', {'argv': ['wc', '-l', 'x.py']})

    def test_shell_text_and_write_probes_stay_refused(self):
        with execution_control.scope(read_scope(True)):
            for args in [{'command': 'rm -rf /'}, {'command': 'git status'},
                         {'argv': ['python', '-m', 'pytest']}, {'argv': ['git', 'commit', '-m', 'x']},
                         {'argv': ['rm', 'x']}, {'argv': []}]:
                with self.assertRaises(PermissionError):
                    capabilities.check('run_command', args)

    def test_without_the_opt_in_nothing_extra_passes(self):
        with execution_control.scope(read_scope(False)):
            with self.assertRaises(PermissionError):
                capabilities.check('run_command', {'argv': ['git', 'status']})

    def test_read_only_permission_level_allows_only_probes(self):
        self.assertEqual(permissions.decide('run_command', {'argv': ['git', 'status']},
                                            level=permissions.READ_ONLY), permissions.ALLOW)
        self.assertEqual(permissions.decide('run_command', {'command': 'ls'},
                                            level=permissions.READ_ONLY), permissions.DENY)
        self.assertEqual(permissions.decide('run_command', {'argv': ['git', 'status']},
                                            level=permissions.READ_ONLY, grants=()), permissions.ALLOW)

    def test_explore_child_can_run_probes(self):
        self.assertIn('run_command', CHILD_TOOLS)
