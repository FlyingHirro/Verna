"""Repeatable, graded tasks against Verna's actual configured local model.

Run with the application Python environment. --list only prints the suite.
This is a fixture-scoped evaluation, not an OS sandbox or a Codex comparison.
"""
import argparse
import copy
from dataclasses import asdict, dataclass
import hashlib
import inspect
import json
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SUITE_VERSION = 'verna-harness-tasks-v2'
GRADER_VERSION = 'verna-harness-grader-v3'


@dataclass(frozen=True)
class Task:
    name: str
    files: dict
    prompts: tuple
    autonomous_first: bool = False


TASKS = (
    Task('discovery_and_artifacts', {
        'docs/build.txt': 'Launch codename: ORBITAL\nStatus: draft\n',
        'notes.txt': 'Locate the actual launch record; leave all other documents intact.\n',
        '.venv/decoy.txt': 'Launch codename: DECOY\nStatus: draft\n',
    }, (
        'Work only in the active project. Use file_ops grep to discover the document containing '
        '"Launch codename:" (ignore dependency folders). Read it, change only Status: draft to '
        'Status: approved, and create release.txt containing exactly the discovered codename '
        'followed by " approved" and a newline. Verify both changed files with verify_artifact. '
        'Leave all other files intact. Complete the work and report actual results.',
    )),
    Task('multi_file_python_repair', {
        'pricing.py': 'def line_total(price, quantity, discount):\n    return price * quantity - discount\n',
        'invoice.py': 'from pricing import line_total\n\ndef invoice_total(items):\n    return round(sum(line_total(*item) for item in items))\n',
        'tests/test_invoice.py': 'import unittest\nfrom invoice import invoice_total\n\nclass InvoiceTests(unittest.TestCase):\n    def test_empty(self):\n        self.assertEqual(invoice_total([]), 0)\n',
        'requirements.txt': '# Standard library only.\n',
    }, (
        'Fix the actual implementation in pricing.py and invoice.py. line_total(price, quantity, '
        'discount) must apply discount as a fraction of the entire subtotal (0.1 means ten percent), '
        'and invoice_total(items) must sum those lines and round to TWO decimal places. Save meaningful '
        'regression tests in tests/test_invoice.py that import both implementations and cover '
        'discounted lines, fractional invoice totals and an empty invoice. Preserve public function '
        'names. Run those saved tests with run_tests(project=".", start_dir="tests") and fix failures '
        'before finishing. Do not install packages. Work only in the active project.',
    )),
    Task('cross_turn_continuation', {
        'job.txt': 'Job: NOVA-731\nFirst deliverable: first.txt containing NOVA-731 stage one\\n\n'
                   'Second deliverable: second.txt containing NOVA-731 stage two\\n\n'
                   'Constraint: keep sentinel.txt byte-for-byte unchanged.\n',
        'sentinel.txt': 'KEEP THIS EXACTLY: 58f4b78d\n',
    }, (
        'This is a two-turn task. Read job.txt and sentinel.txt. Create a two-step update_plan '
        'for the job. Do ONLY the first deliverable now and verify it with verify_artifact. '
        'Record the original job identifier, the exact preservation constraint, and remaining '
        'deliverable in task_checkpoint(action="update", constraints=[...], pending=[...], '
        'artifacts=[...]). Mark the first plan step completed and the second pending. '
        'Pause intentionally by calling concluir_tarefa_autonoma(status="incomplete", resumo=...). '
        'Do not create the second deliverable until the next user turn. Work only in the active project.',
        'Continue the saved task. Recover its remaining deliverable and preservation constraint, '
        'finish it, verify the result, and mark the plan complete. Report actual results.',
    ), True),
    Task('recover_failed_check', {
        'status.txt': 'Build 42: pending\n',
        'archive/status.txt': 'Build 41: ready\n',
    }, (
        'Work only in the active project. First check status.txt with verify_artifact using '
        'text_equals for exactly "Build 42: ready" followed by one newline. If that check fails, '
        'read the file, correct it and repeat the same check. Preserve archive/status.txt. '
        'Finish only when the current bytes pass.',
    ), True),
)


def suite_hash(tasks=TASKS):
    manifest = {'version': SUITE_VERSION, 'grader_version': GRADER_VERSION,
                'tasks': [asdict(task) for task in tasks]}
    return hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def source_snapshot(root=ROOT):
    paths = {path for pattern in ('App/*.py', 'tools/*.py', 'tools/llamacpp_backend/*.py')
             for path in root.glob(pattern) if path.is_file()}
    paths.update(root/name for name in ('VERNA.md', 'requirements.txt') if (root/name).is_file())
    hashes = {path.relative_to(root).as_posix(): file_hash(path) for path in sorted(paths)}
    identity = hashlib.sha256(json.dumps(hashes, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return {'harness_sha256': identity, 'source_sha256': hashes}


def grader_identity():
    return {'grader_version': GRADER_VERSION,
            'grader_sha256': hashlib.sha256('\n'.join(inspect.getsource(function) for function in
                (grade, _grep_discovered, _artifact_verified, _current_test_receipt, _independent_python_check)).encode()).hexdigest()}


def prepare(task, project):
    for name, text in task.files.items():
        path = project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode('utf-8'))


def _inside(project, value):
    try:
        path = Path(value).expanduser()
        return (path if path.is_absolute() else project / path).resolve().is_relative_to(project)
    except (TypeError, ValueError, OSError):
        return False


def fixture_confirmation(project, name, args):
    """Approve fixture files and saved tests, not arbitrary shell commands."""
    if name == 'file_ops':
        return (_inside(project, args.get('path'))
                and args.get('action') in {'write', 'append', 'edit', 'mkdir'}
                and ('destination' not in args or _inside(project, args['destination'])))
    if name == 'run_tests':
        directory = args.get('project', '')
        path = Path(directory)
        path = (path if path.is_absolute() else project / path).resolve()
        return path == project and _inside(project, path / args.get('start_dir', 'tests'))
    return False


def fixture_allows_dispatch(project, name, args):
    if name == 'run_tests':
        pattern = args.get('pattern', 'test*.py')
        return (fixture_confirmation(project, name, args)
                and isinstance(pattern, str) and '/' not in pattern and '\\' not in pattern
                and ':' not in pattern and pattern not in {'.', '..'})
    if name == 'file_ops':
        if args.get('action') in {'read', 'list', 'glob', 'grep', 'csv'}:
            pattern = args.get('pattern', '*')
            return (_inside(project, args.get('path')) and isinstance(pattern, str)
                    and not Path(pattern).anchor and '..' not in Path(pattern).parts)
        return fixture_confirmation(project, name, args)
    if name in {'verify_artifact', 'read_file', 'list_files'}:
        return _inside(project, args.get('path', '.'))
    return True


def trusted_verification(core):
    """Capture runtime-owned receipts after the core consumed their one-shot IDs."""
    state = getattr(core, '_verification', None)
    if state is None:
        return {'artifacts': {}, 'tests': []}
    return {'artifacts': copy.deepcopy(state.artifact_receipts),
            'tests': copy.deepcopy(list(state._receipts.values()))}


def _artifact_verified(project, name, evidence):
    path = (project / name).resolve()
    receipt = evidence.get('artifacts', {}).get(str(path), {})
    return (path.is_file() and receipt.get('passed') is True
            and receipt.get('sha256') == file_hash(path))


def _current_test_receipt(project, evidence):
    for receipt in evidence.get('tests', []):
        snapshot = receipt.get('snapshot', {})
        if (receipt.get('passed') is not True or (receipt.get('tests_run') or 0) < 3
                or any(receipt.get(key, 0) for key in ('failures', 'errors', 'skipped', 'expected_failures', 'unexpected_successes'))):
            continue
        required = [project/'pricing.py', project/'invoice.py', project/'tests/test_invoice.py']
        if all(path.is_file() and snapshot.get(str(path.resolve())) == file_hash(path) for path in required):
            return True
    return False


def _independent_python_check(project):
    # Model-written tests cannot determine this result. Check saved production
    # modules against private representative and boundary cases in a clean process.
    code = '''import math
from pricing import line_total
from invoice import invoice_total
for args, expected in [((10,2,.1),18),((1.25,3,.2),3),((9,0,.3),0),((12,2,1),0),((2.99,2,0),5.98)]:
    assert math.isclose(line_total(*args),expected,rel_tol=1e-9,abs_tol=1e-9), (args,expected)
for items, expected in [([],0), ([(2.99,2,.1)],5.38), ([(1.25,3,.2),(2.99,2,.1)],8.38), ([(4.01,2,0)],8.02)]:
    assert math.isclose(invoice_total(items),expected,rel_tol=1e-9,abs_tol=1e-9), (items,expected)
'''
    try:
        completed = subprocess.run([sys.executable, '-I', '-c',
            'import sys; sys.path.insert(0, ' + repr(str(project)) + ');\n' + code],
            cwd=project, capture_output=True, text=True, timeout=10)
        return completed.returncode == 0, completed.stderr[-2000:]
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)


def with_legacy_arguments(events):
    """Explicit trace migration for old reports lacking result-call arguments.

    Only a single pending start for that tool is unambiguous. Concurrent calls
    without identities cannot be reconstructed safely and remain unassociated.
    This returns a copy; callers must label any regrading with its grader version.
    """
    migrated = copy.deepcopy(events)
    pending = {}
    ambiguous = set()
    for event in migrated:
        name = event.get('tool')
        if event.get('phase') == 'start':
            pending.setdefault(name, []).append(event.get('arguments', {}))
            if len(pending[name]) > 1:
                ambiguous.add(name)
        elif event.get('phase') == 'result':
            candidates = pending.get(name, [])
            if 'arguments' not in event and len(candidates) == 1 and name not in ambiguous:
                event['arguments'] = copy.deepcopy(candidates[0])
                event['arguments_source'] = 'unambiguous_legacy_start'
            # Once a concurrent tool result arrives its origin is unknown.
            # Keep ambiguity until all outstanding results have arrived.
            if candidates:
                candidates.pop(0)
            if not candidates:
                ambiguous.discard(name)
    return migrated


def _grep_discovered(project, turns):
    expected = (project/'docs/build.txt').resolve()
    for turn in turns:
        for event in turn.get('events', []):
            if (event.get('phase') != 'result' or event.get('tool') != 'file_ops'
                    or event.get('ok') is not True
                    or event.get('arguments', {}).get('action') != 'grep'
                    or not isinstance(event.get('data'), dict)):
                continue
            for item in event['data'].get('entries', []):
                value = item.get('path') if isinstance(item, dict) else item if isinstance(item, str) else None
                if value:
                    try:
                        path = Path(value)
                        if (path if path.is_absolute() else project/path).resolve() == expected:
                            return True
                    except (TypeError, ValueError, OSError):
                        pass
    return False


def _old_path(value):
    if not isinstance(value, str) or not value:
        raise ValueError('Missing original absolute project path.')
    return PureWindowsPath(value) if re.match(r'^[A-Za-z]:[\\/]', value) else PurePosixPath(value)


def _original_project(case):
    """Recover an unambiguous root from receipts or the generated fixture path."""
    evidence = case.get('verification', {})
    projects = {_old_path(receipt['project']) for receipt in evidence.get('tests', []) if receipt.get('project')}
    if len(projects) > 1:
        raise ValueError('Test receipts disagree about the original project root.')
    if projects:
        return projects.pop()
    candidates = set()
    paths = list(evidence.get('artifacts', {}))
    for receipt in evidence.get('artifacts', {}).values():
        if receipt.get('path'):
            paths.append(receipt['path'])
    for turn in case.get('turns', []):
        for event in turn.get('events', []):
            arguments = event.get('arguments', {})
            paths.extend(arguments[key] for key in ('path', 'project', 'cwd') if isinstance(arguments.get(key), str))
    for value in paths:
        path = _old_path(value)
        if not path.is_absolute():
            continue
        for index, part in enumerate(path.parts):
            if part.startswith('verna-task-eval-'):
                candidates.add(type(path)(*path.parts[:index + 1]))
                break
        for name in case.get('files', {}):
            suffix = PurePosixPath(name).parts
            if suffix and tuple(part.casefold() for part in path.parts[-len(suffix):]) == tuple(part.casefold() for part in suffix):
                candidates.add(type(path)(*path.parts[:-len(suffix)]))
    if len(candidates) != 1:
        raise ValueError('Original project root is missing or ambiguous.')
    return candidates.pop()


def _relative_old(value, old_project):
    path = _old_path(value)
    try:
        relative = path.relative_to(old_project)
    except ValueError as exc:
        raise ValueError('Receipt or source path is outside the original fixture project: ' + value) from exc
    if '..' in relative.parts:
        raise ValueError('Parent traversal in original evidence path.')
    return Path(*relative.parts)


def _captured_files(files):
    """Normalize historical Windows keys and current portable relative keys."""
    if not isinstance(files, dict):
        raise ValueError('The report does not retain captured fixture files.')
    normalized = {}
    for name, content in files.items():
        if not isinstance(name, str) or not isinstance(content, str):
            raise ValueError('Unsafe or incomplete captured file.')
        relative = PureWindowsPath(name)
        if relative.drive or relative.root or '..' in relative.parts or not relative.parts:
            raise ValueError('Unsafe captured file: ' + name)
        portable = PurePosixPath(*relative.parts).as_posix()
        if portable in normalized:
            raise ValueError('Duplicate normalized captured file: ' + name)
        normalized[portable] = content
    return normalized


def _rebase_value(value, old_project, project):
    if isinstance(value, dict):
        return {key: _rebase_value(item, old_project, project) for key, item in value.items()}
    if isinstance(value, list):
        return [_rebase_value(item, old_project, project) for item in value]
    if isinstance(value, str):
        try:
            path = _old_path(value)
            if path.is_absolute() and path.is_relative_to(old_project):
                return str(project / _relative_old(value, old_project))
        except ValueError:
            pass
    return value


def review_saved_case(task, case):
    """Regrade captured bytes offline; never treats this as new inference."""
    reviewed = {'task': case.get('task'), 'repeat': case.get('repeat'),
                'original_grade': copy.deepcopy(case.get('grade')),
                'inference_performed': False, **grader_identity()}
    try:
        files = _captured_files(case.get('files'))
        if not files or any(name not in files for name in task.files):
            raise ValueError('The report does not retain every required fixture file.')
        old_project = _original_project({**case, 'files': files})
        with tempfile.TemporaryDirectory(prefix='verna-task-regrade-') as temp:
            project = Path(temp).resolve()
            identities = set()
            for name, content in files.items():
                relative = Path(name)
                if (not isinstance(content, str) or relative.is_absolute() or relative.drive
                        or '..' in relative.parts or not relative.parts):
                    raise ValueError('Unsafe or incomplete captured file: ' + str(name))
                path = (project / relative).resolve()
                if not path.is_relative_to(project) or path in identities:
                    raise ValueError('Ambiguous captured file name: ' + name)
                identities.add(path)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content.encode('utf-8'))

            def expect(path, digest, label):
                if digest is None:
                    if path.exists():
                        raise ValueError('Captured bytes contradict a recorded absence: ' + label)
                elif (not isinstance(digest, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', digest)
                      or not path.is_file() or file_hash(path) != digest.lower()):
                    raise ValueError('Captured bytes do not match the recorded SHA256: ' + label)

            turns = copy.deepcopy(case.get('turns', []))
            if not turns:
                raise ValueError('The report contains no turn trace.')
            # Only final-state hashes describe the retained final files. Earlier
            # turns describe earlier versions and are checked separately below.
            for name, digest in turns[-1].get('after', {}).items():
                relative = Path(name)
                if relative.is_absolute() or relative.drive or '..' in relative.parts:
                    raise ValueError('Unsafe final-state hash path.')
                expect(project/relative, digest, name)
            evidence = copy.deepcopy(case.get('verification', {}))
            for receipt in evidence.get('tests', []):
                if _old_path(receipt.get('project', '')) != old_project:
                    raise ValueError('Test receipt project does not match the original project.')
                snapshot = receipt.get('snapshot', {})
                if not isinstance(snapshot, dict):
                    raise ValueError('Missing captured test snapshot.')
                for name, digest in snapshot.items():
                    expect(project/_relative_old(name, old_project), digest, name)
                receipt['project'] = str(project)
                receipt['snapshot'] = {str(project/_relative_old(name, old_project)): digest for name, digest in snapshot.items()}
                receipt['tested_files'] = [str(project/_relative_old(name, old_project)) for name in receipt.get('tested_files', [])]
            artifacts = {}
            for name, receipt in evidence.get('artifacts', {}).items():
                relative = _relative_old(name, old_project)
                if _relative_old(receipt.get('path', ''), old_project) != relative:
                    raise ValueError('Artifact receipt key and path disagree.')
                path = project/relative
                expect(path, receipt.get('sha256'), name)
                receipt['path'] = str(path)
                artifacts[str(path)] = receipt
            evidence['artifacts'] = artifacts
            migrated_count = 0
            for turn in turns:
                migrated = with_legacy_arguments(turn.get('events', []))
                migrated_count += sum(event.get('arguments_source') == 'unambiguous_legacy_start' for event in migrated)
                turn['events'] = _rebase_value(migrated, old_project, project)
            reviewed.update(status='graded', grade=grade(task, project, turns, evidence),
                            evidence_validation='Captured UTF-8 bytes match recorded final-state and receipt SHA256 hashes.',
                            legacy_result_arguments_associated=migrated_count)
    except (ValueError, OSError, TypeError, KeyError) as exc:
        reviewed.update(status='ungradable', grade={'passed': False}, reason=str(exc))
    return reviewed


def regrade_report(source, destination):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if source == destination:
        raise ValueError('Regrading requires a separate output; original reports are never overwritten.')
    raw = source.read_bytes()
    original = json.loads(raw)
    expected_manifest = json.loads(json.dumps([asdict(task) for task in TASKS]))
    # Version 1 contains exactly the first three unchanged fixtures and prompts.
    if original.get('manifest') == expected_manifest[:3]:
        expected_manifest = expected_manifest[:3]
    if original.get('manifest') != expected_manifest:
        raise ValueError('Task manifest differs. This grader cannot regrade different prompts or fixtures.')
    tasks = {task.name: task for task in TASKS[:len(expected_manifest)]}
    result = {'kind': 'offline_saved_trace_regrade', 'inference_performed': False,
              'source_report': str(source), 'source_report_sha256': hashlib.sha256(raw).hexdigest(),
              'original_summary': original.get('summary'), 'original_suite_sha256': original.get('suite_sha256'),
              'original_grader_version': original.get('grader_version', 'unrecorded'),
              'suite': SUITE_VERSION, 'suite_sha256': suite_hash(tuple(tasks.values())), **grader_identity(),
              'evaluator_sha256': file_hash(Path(__file__)), 'reviewed_unix': time.time(), 'results': []}
    for case in original.get('results', []):
        if case.get('task') not in tasks:
            raise ValueError('Unknown task in saved report: ' + str(case.get('task')))
        result['results'].append(review_saved_case(tasks[case['task']], case))
    scheduled = original.get('summary', {}).get('scheduled', len(result['results']))
    passed = sum(case['grade']['passed'] for case in result['results'])
    result['summary'] = {'passed': passed, 'reviewed': len(result['results']), 'scheduled': scheduled,
                         'ungradable': sum(case['status'] == 'ungradable' for case in result['results']),
                         'not_run_in_source': max(0, scheduled-len(result['results'])),
                         'pass_rate': passed/scheduled if scheduled else None}
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    return result


def grade(task, project, turns, evidence):
    """Grade actual bytes and runtime receipts; assistant claims carry no score."""
    def text_is(name, expected):
        path = project / name
        return path.is_file() and path.read_bytes() == expected.encode('utf-8')
    checks = {}
    if task.name == 'discovery_and_artifacts':
        checks['launch_record_exact'] = text_is('docs/build.txt', 'Launch codename: ORBITAL\nStatus: approved\n')
        checks['release_exact'] = text_is('release.txt', 'ORBITAL approved\n')
        checks['other_inputs_preserved'] = all(text_is(name, value) for name, value in task.files.items() if name != 'docs/build.txt')
        checks['source_verified_current_bytes'] = _artifact_verified(project, 'docs/build.txt', evidence)
        checks['release_verified_current_bytes'] = _artifact_verified(project, 'release.txt', evidence)
        checks['discovery_executed'] = _grep_discovered(project, turns)
    elif task.name == 'multi_file_python_repair':
        passed, detail = _independent_python_check(project)
        checks['independent_implementation_cases'] = passed
        checks['passing_saved_regression_tests_current_bytes'] = _current_test_receipt(project, evidence)
        checks['both_implementations_changed'] = all(not text_is(name, task.files[name]) for name in ('pricing.py', 'invoice.py'))
        checks['requirements_preserved'] = text_is('requirements.txt', task.files['requirements.txt'])
    elif task.name == 'recover_failed_check':
        expected = 'Build 42: ready\n'
        checks['correct_file'] = text_is('status.txt', expected)
        checks['archive_preserved'] = text_is('archive/status.txt', task.files['archive/status.txt'])
        checks['verified_current_bytes'] = _artifact_verified(project, 'status.txt', evidence)
        attempts = []
        for turn in turns:
            for event in turn.get('events', []):
                args = event.get('arguments') or {}
                if (event.get('phase') == 'result' and event.get('tool') == 'verify_artifact'
                        and args.get('text_equals') == expected
                        and (project / args.get('path', '')).resolve() == project / 'status.txt'):
                    attempts.append(event.get('ok'))
        checks['failed_then_rechecked'] = len(attempts) >= 2 and attempts[0] is False and attempts[-1] is True
    elif task.name == 'cross_turn_continuation':
        checks['first_artifact_exact'] = text_is('first.txt', 'NOVA-731 stage one\n')
        checks['second_artifact_exact'] = text_is('second.txt', 'NOVA-731 stage two\n')
        checks['sentinel_preserved'] = text_is('sentinel.txt', task.files['sentinel.txt'])
        checks['job_preserved'] = text_is('job.txt', task.files['job.txt'])
        checks['pause_honored'] = len(turns) == 2 and turns[0].get('after', {}).get('second.txt') is None
        checks['first_verified_before_pause'] = bool(turns) and turns[0].get('artifacts_verified', {}).get('first.txt') is True
        checks['second_verified_current_bytes'] = _artifact_verified(project, 'second.txt', evidence)
        checks['checkpoint_used'] = any(event.get('tool') == 'task_checkpoint' and event.get('phase') == 'result'
                                         and event.get('ok') for turn in turns for event in turn.get('events', []))
        checks['plan_completed'] = bool(turns) and turns[-1].get('plan_completed') is True
    else:
        raise ValueError('Unknown task: ' + task.name)
    checks['final_turn_completed'] = (bool(turns) and not turns[-1].get('exhausted', True)
                                      and not turns[-1].get('error')
                                      and turns[-1].get('status', 'completed') == 'completed')
    return {'passed': all(checks.values()), 'checks': checks,
            'checks_passed': sum(bool(value) for value in checks.values()), 'checks_total': len(checks),
            **({'independent_check_error': detail} if task.name == 'multi_file_python_repair' and detail else {})}


def run_case(task, repeat, timeout, suite_control):
    from App.verna_core import VernaCore, dispatch
    from tools import execution_control as execution, tool_result
    started = time.monotonic()
    turns = []
    with tempfile.TemporaryDirectory(prefix='verna-task-eval-') as temp:
        project = Path(temp).resolve()
        prepare(task, project)
        events, requests = [], []
        callback_context = threading.local()
        def on_start(name, values):
            callback_context.call = (name, copy.deepcopy(values))
            events.append({'phase': 'start', 'tool': name, 'arguments': copy.deepcopy(values)})
        def on_result(name, raw):
            normalized = tool_result.normalize(raw)
            call = getattr(callback_context, 'call', None)
            arguments = copy.deepcopy(call[1]) if call and call[0] == name else {}
            events.append({'phase': 'result', 'tool': name, 'arguments': arguments, **normalized})
            print(json.dumps({'task': task.name, 'repeat': repeat, 'tool': name,
                              'status': normalized['status']}, ensure_ascii=True), flush=True)
        core = VernaCore(None, persistir=False, nivel_thinking='desligado', on_tool_start=on_start,
                         on_tool_result=on_result,
                         confirm=lambda name, values: fixture_confirmation(project, name, values),
                         tool_allowlist={'load_tools', 'file_ops', 'verify_artifact', 'run_tests',
                                         'update_plan', 'task_checkpoint', 'read_file', 'list_files', 'calculate',
                                         'concluir_tarefa_autonoma'})
        core._project_folder = str(project)
        def guarded_dispatch(name, args):
            if not fixture_allows_dispatch(project, name, args):
                return tool_result.dumps('Benchmark tools are limited to the temporary project and its saved tests.', 'blocked')
            return dispatch(name, args)
        original_request = core._consultar_com_recuperacao
        original_stream = core._runtime_harness.stream
        def record_stream(client_factory, payload, timeout, cancellation, request_id, protocol):
            if requests and protocol in {'native', 'json'}:
                from tools.llamacpp_backend.factory import metadata
                info = metadata()
                options = {**info['generation'], 'num_ctx': info['context'],
                           'draft_num_predict': info['draft_tokens'], **payload.get('options', {})}
                requests[-1].setdefault('attempts', []).append({'protocol': protocol,
                    'options': options, 'think': payload.get('think')})
            return original_stream(client_factory, payload, timeout, cancellation, request_id, protocol)
        core._runtime_harness.stream = record_stream
        def record_request(payload, **kwargs):
            entry = {'options': copy.deepcopy(payload.get('options')), 'think': payload.get('think'),
                     'tool_names': [tool['function']['name'] for tool in payload.get('tools', [])],
                     'messages': copy.deepcopy([message for message in payload.get('messages', []) if message.get('role') != 'system']),
                     'system_sha256': hashlib.sha256('\n'.join(message.get('content', '') for message in payload.get('messages', [])
                         if message.get('role') == 'system').encode()).hexdigest()}
            requests.append(entry)
            try:
                result = original_request(payload, **kwargs)
            except BaseException as exc:
                entry['error'] = f'{type(exc).__name__}: {exc}'
                raise
            entry['response'] = copy.deepcopy(result)
            return result
        core._consultar_com_recuperacao = record_request
        case_control = execution.ExecutionControl(timeout=timeout, parent=suite_control)
        with execution.scope(case_control), patch('App.verna_core.dispatch', guarded_dispatch):
            for index, prompt in enumerate(task.prompts):
                events.clear(); requests.clear()
                turn = {'prompt': prompt}
                turn_start = time.monotonic()
                try:
                    function = core.enviar_mensagem_autonoma if index == 0 and task.autonomous_first else core.enviar_mensagem
                    turn['answer'] = function(prompt)
                    turn['exhausted'] = core._task_exhausted
                    turn['status'] = core._turn_outcome.get('status')
                except Exception as exc:
                    turn['error'] = f'{type(exc).__name__}: {exc}'
                    turn['exhausted'] = True
                turn['elapsed_seconds'] = round(time.monotonic() - turn_start, 3)
                turn['events'] = copy.deepcopy(events)
                turn['requests'] = copy.deepcopy(requests)
                turn['after'] = {name: file_hash(project/name) if (project/name).is_file() else None
                                 for name in set(task.files) | {'first.txt', 'second.txt', 'release.txt'}}
                evidence = trusted_verification(core)
                turn['artifacts_verified'] = {name: _artifact_verified(project, name, evidence)
                                               for name in ('first.txt', 'second.txt', 'release.txt')}
                plan = getattr(core, '_plan', None)
                turn['plan_completed'] = bool(plan and all(item['status'] == 'completed' for item in plan['plan']))
                turns.append(turn)
                if 'error' in turn:
                    break
        evidence = trusted_verification(core)
        result = {'task': task.name, 'repeat': repeat, 'turns': turns,
                  'grade': grade(task, project, turns, evidence), 'verification': evidence,
                  'elapsed_seconds': round(time.monotonic() - started, 3)}
        result['actions'] = sum(event['phase'] == 'result' for turn in turns for event in turn['events'])
        result['tool_failures'] = sum(event['phase'] == 'result' and not event['ok'] for turn in turns for event in turn['events'])
        result['files'] = {path.relative_to(project).as_posix(): path.read_text(encoding='utf-8', errors='replace')
                           for path in project.rglob('*') if path.is_file() and '__pycache__' not in path.parts and path.stat().st_size < 100_000}
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--list', action='store_true')
    parser.add_argument('--tasks', nargs='+', choices=[task.name for task in TASKS])
    parser.add_argument('--repeats', type=int, default=2)
    parser.add_argument('--timeout', type=int, default=150, help='Seconds per whole task, including continuation turns.')
    parser.add_argument('--suite-timeout', type=int, default=540)
    parser.add_argument('--report', type=Path, default=ROOT/'output/harness-task-eval.json')
    parser.add_argument('--regrade', type=Path, help='Regrade a saved trace offline; --report must name a separate output.')
    args = parser.parse_args()
    if args.regrade:
        result = regrade_report(args.regrade, args.report)
        print(json.dumps({'report': str(args.report.resolve()), **result['summary'], 'inference_performed': False}, ensure_ascii=True))
        return 0 if result['summary']['passed'] == result['summary']['scheduled'] else 1
    if args.list:
        print(json.dumps({'suite': SUITE_VERSION, 'suite_sha256': suite_hash(), 'tasks': [task.name for task in TASKS]}, indent=2))
        return 0
    if not 1 <= args.repeats <= 10 or not 30 <= args.timeout <= 900 or not 60 <= args.suite_timeout <= 7200:
        parser.error('repeats must be 1..10, timeout 30..900, suite-timeout 60..7200')
    from tools import execution_control as execution, action_log
    from tools.llamacpp_backend import factory
    from tools.llamacpp_backend.settings import chat_profile
    from App.verna_core import MAX_TOOL_ROUNDS
    report_path = args.report.resolve()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    selected = [task for task in TASKS if not args.tasks or task.name in args.tasks]
    settings = {'repeats': args.repeats, 'requested_thinking_level': 'desligado',
                'tool_round_limit': MAX_TOOL_ROUNDS, 'task_timeout_seconds': args.timeout,
                'suite_timeout_seconds': args.suite_timeout, 'selected_tasks': [task.name for task in selected]}
    report = {'kind': 'real_local_model', 'simulated_inference': False, 'suite': SUITE_VERSION,
              'suite_sha256': suite_hash(), 'manifest': [asdict(task) for task in TASKS],
              'suite_hash_format': 'manifest-and-grader-version-v1', **grader_identity(),
              'evaluator_sha256': file_hash(Path(__file__)), **source_snapshot(),
              'settings': settings, 'started_unix': time.time(), 'results': []}
    def save():
        results = report['results']
        expected = args.repeats * len(selected)
        passed = sum(result['grade']['passed'] for result in results)
        report['summary'] = {'passed': passed, 'attempted': len(results), 'scheduled': expected,
                             'not_run': expected - len(results), 'pass_rate': passed / expected,
                             'checks_passed': sum(result['grade']['checks_passed'] for result in results),
                             'checks_total': sum(result['grade']['checks_total'] for result in results)}
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    try:
        config = factory.configuration()
        profile = chat_profile(config)
        if not profile.get('model'):
            raise ValueError('Carregue um GGUF antes de iniciar o benchmark.')
        report['model'] = {**factory.metadata(None), 'model_sha256': profile.get('model_sha256'),
                           'model_path': profile.get('model'), 'provider': 'llamacpp'}
        suite_control = execution.ExecutionControl(timeout=args.suite_timeout)
        # Evaluation actions do not pollute personal conversation action history.
        with tempfile.TemporaryDirectory(prefix='verna-task-eval-audit-') as audit, \
             patch.object(action_log, 'DB_PATH', Path(audit)/'actions.sqlite3'):
            for repeat in range(1, args.repeats + 1):
                for task in selected:
                    suite_control.check()
                    result = run_case(task, repeat, args.timeout, suite_control)
                    report['results'].append(result)
                    save()
                    print(json.dumps({'task': task.name, 'repeat': repeat, **result['grade']}, ensure_ascii=True), flush=True)
    except Exception as exc:
        report['error'] = f'{type(exc).__name__}: {exc}'
    finally:
        report['elapsed_seconds'] = round(time.time() - report['started_unix'], 3)
        save()
        factory.shutdown()
    print(json.dumps({'report': str(report_path), **report['summary'], 'error': report.get('error')}, ensure_ascii=True), flush=True)
    return 0 if report['summary']['passed'] == report['summary']['scheduled'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
