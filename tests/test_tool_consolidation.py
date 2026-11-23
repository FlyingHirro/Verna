"""Retired tools leave one file interface without widening reader privileges."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from App.subagentes import SubAgente
from App.verna_core import VernaCore
from tools import registry, file_ops, tool_result


class ToolConsolidationTests(unittest.TestCase):
    def test_removed_tools_are_not_advertised_and_never_auto_execute_replacements(self):
        names = {s['function']['name'] for s in registry.TOOLS}
        self.assertTrue({'read_file', 'list_files', 'file_search'}.isdisjoint(names))
        with patch.dict(registry._DISPATCH, {'file_ops': lambda _: self.fail('unexpected execution')}):
            for old, action in registry.RETIRED_TOOLS.items():
                result = tool_result.normalize(registry.dispatch(old, {}))
                self.assertFalse(result['ok'])
                self.assertEqual(result['data']['replacement'], {'name':'file_ops','action':action})

    def test_replacement_search_listing_and_paged_read_work_together(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); (root/'nested').mkdir()
            path = root/'nested'/'report.txt'; path.write_text('header\nárea alvo\ntail\n', encoding='utf-8')
            listing = json.loads(file_ops.run({'action':'list','path':str(root),'limit':1}))
            self.assertEqual(listing['entries'], ['nested/'])
            found = json.loads(file_ops.run({'action':'glob','path':str(root),'pattern':'*report*'}))
            self.assertEqual(found['entries'], [str(path)])
            match = json.loads(file_ops.run({'action':'grep','path':str(root),'regex':'área','literal':True}))['entries'][0]
            page = json.loads(file_ops.run({'action':'read','path':match['path'],'start_line':match['line'],'max_chars':9}))
            self.assertEqual(page['text'], 'área alvo')

    def test_specialized_reader_can_read_but_cannot_write_through_file_ops(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'note.txt'; path.write_text('actual content',encoding='utf-8')
            agent = SubAgente('leitura', confirm=lambda *_: self.fail('reader asked to write'))
            schema = next(s['function']['parameters'] for s in agent._tools_envio if s['function']['name']=='file_ops')
            self.assertNotIn('write', schema['properties']['action']['enum'])
            blocked = agent._executar_uma_chamada('file_ops', {'action':'write','path':str(path),'text':'overwritten'})
            self.assertEqual(tool_result.normalize(blocked)['status'], 'blocked')
            self.assertEqual(path.read_text(), 'actual content')
            listed = file_ops.run({'action':'list','path':folder})
            agent._ao_resultado('file_ops', listed)
            self.assertEqual(agent._leituras_ok, 0)
            read = agent._executar_uma_chamada('file_ops', {'action':'read','path':str(path)})
            agent._ao_resultado('file_ops', read)
            self.assertEqual(agent._leituras_ok, 1)
            agent._ao_resultado('file_ops', file_ops.run({'action':'grep','path':str(path),'regex':'actual'}))
            self.assertEqual(agent._leituras_ok, 2)
            table = Path(folder)/'values.csv'; table.write_text('value\n2\n', encoding='utf-8')
            agent._ao_resultado('file_ops', file_ops.run({'action':'csv','path':str(table)}))
            self.assertEqual(agent._leituras_ok, 3)

    def test_text_attachment_uses_the_retained_tool_and_correct_action(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'note.txt'; path.write_text('attached content',encoding='utf-8')
            core = VernaCore(None,persistir=False)
            core._processar_anexos([str(path)])
            request, result = core.historico[-2:]
            call = request['tool_calls'][0]
            self.assertEqual(call['function']['name'], 'file_ops')
            self.assertEqual(call['function']['arguments']['action'], 'read')
            self.assertEqual(result['tool_call_id'], call['id'])
            self.assertIn('attached content', result['content'])


if __name__ == '__main__': unittest.main()

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())
