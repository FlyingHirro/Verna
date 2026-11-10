"""Real configured-model smoke test; writes only an isolated temporary task file.

Run with the application environment: python experiments/harness_power_smoke.py
The report records actual tools/results; it is not a comparative model benchmark.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from App.verna_core import VernaCore
from tools import tool_result
from tools.llamacpp_backend import factory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', type=Path, default=ROOT / 'output/harness-power-smoke.json')
    parser.add_argument('--timeout', type=int, default=600)
    args = parser.parse_args()
    os.environ['VERNA_TASK_TIMEOUT'] = str(max(30, args.timeout))
    report = {'kind': 'live_local_model', 'started': time.time(), 'events': []}
    report_path = args.report.resolve()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='verna-harness-smoke-') as temp:
        project = Path(temp).resolve()
        target = project / 'note.txt'
        target.write_bytes(b'ready\n')
        code = "from pathlib import Path; print(Path('note.txt').read_text())"
        argv = [Path(sys.executable).as_posix(), '-c', code]

        def observe(name, raw):
            result = tool_result.normalize(raw)
            report['events'].append({'tool': name, 'status': result['status'], 'data': result['data']})
            message = {'tool': name, 'status': result['status']}
            if result['error']:
                message['error'] = result['error']['message'][:250]
            print(json.dumps(message, ensure_ascii=True), flush=True)

        def confirm(name, values):
            # The smoke test authorizes only this disposable file and a known
            # command that reads it. It cannot approve arbitrary model commands.
            if name == 'file_ops':
                return (Path(values.get('path', '')).resolve() == target
                        and values.get('action') in {'write', 'append', 'edit'})
            if name == 'run_command':
                supplied = values.get('argv')
                return (Path(values.get('cwd', '')).resolve() == project
                        and isinstance(supplied, list) and len(supplied) == 3
                        and Path(supplied[0]).resolve() == Path(sys.executable).resolve()
                        and supplied[1:] == argv[1:])
            return False

        core = VernaCore(None, persistir=False, confirm=confirm, on_tool_result=observe,
                         nivel_thinking='desligado', tool_allowlist={
                             'load_tools', 'file_ops', 'run_command', 'process_session',
                             'verify_artifact', 'update_plan', 'read_file', 'list_files', 'calculate'})
        core._project_folder = str(project)
        request = (
            'Complete this small real tool smoke test. Work only in the active project directory. '
            'Load file_ops, run_command, verify_artifact. Read note.txt, precisely edit ready to powerful, '
            'then use run_command with the active project cwd and this exact argv: '
            + json.dumps(argv) + '. Verify note.txt with verify_artifact contains="powerful". '
            'Reply briefly with the observed content and exit code. '
            'Do not claim success without those results.')
        try:
            report['model'] = factory.metadata(None)
            report['answer'] = core.enviar_mensagem(request)
            report['exhausted'] = core._task_exhausted
            report['actual_content'] = target.read_text(encoding='utf-8')
            report['history'] = core.historico[1:]
            report['success'] = (
                not core._task_exhausted and report['actual_content'] == 'powerful\n'
                and any(e['tool'] == 'run_command' and e['status'] == 'ok' for e in report['events'])
                and any(e['tool'] == 'verify_artifact' and e['status'] == 'ok' for e in report['events']))
        except Exception as exc:
            report['error'] = f'{type(exc).__name__}: {exc}'
            report['success'] = False
        finally:
            report['elapsed_seconds'] = round(time.time() - report['started'], 2)
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
            factory.shutdown()
    print(json.dumps({key: report.get(key) for key in ('success', 'elapsed_seconds', 'answer', 'error')},
                     ensure_ascii=True), flush=True)
    return 0 if report['success'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
