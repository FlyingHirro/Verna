"""Real command output survives delivery and can resume after context trimming."""
import json
from pathlib import Path
import tempfile
import os
import unittest
from unittest.mock import patch

from App.verna_core import VernaCore
from tools import action_log, execute_code, process_session, tool_result


class CommandOutputRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        audit = patch.object(action_log, 'DB_PATH', self.root/'audit.sqlite3')
        audit.start(); self.addCleanup(audit.stop)

    def execute(self, code, **kwargs):
        return tool_result.payload(execute_code.run({'language':'python','code':code,'cwd':str(self.root), **kwargs}))

    def test_unused_stderr_budget_is_available_to_stdout(self):
        data = self.execute("import sys; sys.stdout.write('x'*12000)", max_output_chars=16000)
        self.assertEqual(data['stdout'], 'x'*12000)
        self.assertFalse(data['truncated'])

    @unittest.skipUnless(os.name == 'nt', 'PowerShell is the default shell on Windows only')
    def test_powershell_can_return_whole_discord_service_with_defaults(self):
        path = Path(__file__).resolve().parents[1]/'App/discord_service.py'
        literal = str(path).replace("'", "''")
        data = tool_result.payload(execute_code.run({'language':'shell',
            'code': f"[Console]::Write((Get-Content -Raw -Encoding UTF8 -LiteralPath '{literal}'))",
            'cwd':str(self.root)}))
        self.assertEqual(data['exit_code'],0,data)
        self.assertEqual(data['stdout'].replace('\r\n','\n'),path.read_text(encoding='utf-8'))
        self.assertFalse(data['truncated'])

    def test_unused_stdout_budget_is_available_to_stderr(self):
        data = self.execute("import sys; sys.stderr.write('e'*12000)", max_output_chars=16000)
        self.assertEqual(data['stderr'], 'e'*12000)
        self.assertFalse(data['truncated'])

    def test_both_streams_share_the_budget_without_starvation(self):
        data = self.execute("import sys; sys.stdout.write('x'*20000);sys.stderr.write('e'*20000)", max_output_chars=16000)
        self.assertEqual(len(data['stdout']), 8000)
        self.assertEqual(len(data['stderr']), 8000)
        self.assertTrue(data['truncated'])

    def test_discord_service_complete_through_execute_code_and_history_pressure(self):
        path = Path(__file__).resolve().parents[1]/'App/discord_service.py'
        expected = path.read_text(encoding='utf-8')
        self.assertGreater(len(expected), 8000)
        core = VernaCore(None,persistir=False,confirm=lambda *_:True)
        core._project_folder = str(self.root)
        core.historico.append({'role':'user','content':'older material '*3500})
        core._mensagem_tarefa = {'role':'user','content':'Use execute_code to read the whole discord_service.py'}
        core.historico.append(core._mensagem_tarefa)
        args = {'language':'python','code':f'from pathlib import Path; print(Path({str(path)!r}).read_text(encoding="utf-8"),end="")'}
        core._append_tool_request({'role':'assistant','tool_calls':[{'function':{'name':'execute_code','arguments':args}}]})
        core._executar_chamadas([('execute_code',args)])
        core._podar_historico()
        result = next(m for m in reversed(core.historico) if m.get('role')=='tool')
        data = tool_result.payload(result['content'])
        self.assertEqual(data['stdout'].replace('\r\n','\n'),expected)
        self.assertFalse(data.get('context_truncated',False))
        self.assertFalse(data['truncated'])

    def test_compacted_command_has_lossless_resume_offsets_and_no_reexecution(self):
        text = ('á😀"\\\n'*8000)+'distinctive tail'
        data = self.execute(f'import sys;sys.stdout.buffer.write({text!r}.encode("utf-8"))')
        envelope = tool_result.dumps(data)
        for budget in (650, 1300, 4000):
            with self.subTest(budget=budget):
                compacted = tool_result.compact(envelope,budget)
                self.assertLessEqual(len(compacted), budget)
                page = tool_result.payload(compacted)
                self.assertNotIn('preview',page)
                recovered = page['stdout']
                follow = page['next_call']['arguments']
                self.assertEqual(follow['stdout_offset'],len(recovered))
                while len(recovered)<len(text):
                    value = tool_result.payload(process_session.run({**follow,'yield_time_ms':0}))
                    recovered += value['stdout']
                    follow = {**follow,'stdout_offset':value['stdout_page']['next_offset']}
                self.assertEqual(recovered,text)
                again = tool_result.payload(tool_result.compact(compacted,budget))
                self.assertEqual(again['next_call']['arguments']['stdout_offset'],len(again['stdout']))

    def test_compacted_command_preserves_errors_with_tiny_budget(self):
        data = self.execute("print('x'*4000)")
        for status in ('error','blocked','cancelled','timeout'):
            with self.subTest(status=status):
                value = tool_result.normalize(data,status)
                value['effects'] = [{'path':'large observed effect '*100}]
                compacted = tool_result.compact(value,650)
                self.assertLessEqual(len(compacted),650)
                result = tool_result.normalize(compacted)
                self.assertEqual(result['status'],status)
                self.assertFalse(result['ok'])
                self.assertEqual(result['data']['next_call']['arguments']['session_id'],data['session_id'])


if __name__=='__main__':unittest.main()

from tests.inference_isolation import isolate_module  # noqa: E402  (unittest-proof isolation)

isolate_module(globals())
