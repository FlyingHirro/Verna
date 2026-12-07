"""action_history: tool/query filters, so one action is found without paging the whole list."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import action_history, action_log, execution_control


class ActionHistoryFilters(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        override = patch.object(action_log, 'DB_PATH', Path(temp.name) / 'actions.db')
        override.start()
        self.addCleanup(override.stop)
        control = execution_control.ExecutionControl()
        control.info = {'conversation_id': 7}
        scope = execution_control.scope(control)
        scope.__enter__()
        self.addCleanup(scope.__exit__, None, None, None)
        self.ids = []
        for tool, arguments in [('file_ops', {'action': 'read', 'path': 'notes.txt'}),
                                ('web_search', {'query': 'quantum tunneling'}),
                                ('file_ops', {'action': 'write', 'path': 'out.txt'})]:
            identity = action_log.begin(tool, arguments, 7)
            action_log.finish(identity, '{"ok": true}', 'ok')
            self.ids.append(identity)

    def listed(self, **args):
        return [entry['id'] for entry in json.loads(action_history.run(args))['actions']]

    def test_tool_filter_returns_only_that_tool_newest_first(self):
        self.assertEqual(self.listed(tool='file_ops', limit=10), [self.ids[2], self.ids[0]])

    def test_query_filter_matches_name_arguments_and_result(self):
        self.assertEqual(self.listed(query='quantum'), [self.ids[1]])
        self.assertEqual(self.listed(query='notes'), [self.ids[0]])
        self.assertEqual(self.listed(query='NOTHING-HERE'), [])

    def test_query_wildcards_are_literal_text(self):
        self.assertEqual(self.listed(query='%notes%'), [])
        self.assertEqual(self.listed(query='_otes'), [])

    def test_filters_combine_with_before(self):
        self.assertEqual(self.listed(tool='file_ops', before=self.ids[2], limit=10), [self.ids[0]])
