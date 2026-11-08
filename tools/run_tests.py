"""Execute unittest discovery and return measured counts, independent of printed claims."""
import json
import os
from pathlib import Path
import tempfile
import collections
import threading
import uuid
import ast
from tools.execute_code import run as execute
from tools.toolkit_support import schema, prop, result
from tools.verification import python_snapshot

_RECEIPTS = collections.OrderedDict()
_LOCK = threading.Lock()


def take_receipt(key):
    with _LOCK:
        return _RECEIPTS.pop(key, None)

SCHEMA = schema('run_tests', 'Run saved Python unittest tests. Returns measured test counts and source hashes. Zero tests, failures, errors, skips, or source changes during testing do not pass. Requires confirmation.', {
    'project': prop(description="Project directory containing the implementation. Use '.' for the current project."),
    'start_dir': prop(description="Test directory relative to project. Default 'tests'. Use '.' when test*.py files are in the project root."),
    'pattern': prop(description='Test filename glob, default test*.py.'),
    'timeout': prop('number', minimum=1, maximum=300),
}, ['project'])


def run(args):
    project = Path(args['project']).resolve(strict=True)
    start = (project / args.get('start_dir', 'tests')).resolve()
    if not start.exists():
        raise ValueError("Test directory does not exist. Use start_dir='.' for tests in the project root, or the actual test directory relative to project.")
    if not start.is_relative_to(project) or not project.is_dir() or not start.is_dir():
        raise ValueError('Test directory must be inside the project')
    before = python_snapshot(project)
    with tempfile.TemporaryDirectory(prefix='verna-tests-') as temp:
        receipt = Path(temp) / 'receipt.json'
        source_data = Path(temp) / 'sources.json'
        data_modules = []
        for filename in before:
            try:
                tree = ast.parse(Path(filename).read_text(encoding='utf-8-sig'))
                if not any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) for node in ast.walk(tree)):
                    data_modules.append(filename)
            except (OSError, SyntaxError, UnicodeError):
                pass
        source_data.write_text(json.dumps(dict(sources=list(before), data_modules=data_modules)), encoding='utf-8')
        code = f'''import json, unittest, sys, os
from pathlib import Path
source_data = json.loads(Path({str(source_data)!r}).read_text(encoding='utf-8'))
sources = set(source_data['sources'])
data_modules = set(source_data['data_modules'])
called = set()
def profile(frame, event, arg):
    if event == 'call':
        filename = os.path.abspath(frame.f_code.co_filename)
        if filename in sources and (frame.f_code.co_flags & 1 or filename in data_modules):
            called.add(filename)
sys.setprofile(profile)
try:
    suite = unittest.defaultTestLoader.discover({str(start)!r}, pattern={args.get('pattern', 'test*.py')!r})
    run = unittest.TextTestRunner(verbosity=2).run(suite)
finally:
    sys.setprofile(None)
Path({str(receipt)!r}).write_text(json.dumps(dict(tested_files=sorted(called), tests_run=run.testsRun, failures=len(run.failures), errors=len(run.errors), skipped=len(run.skipped), expected_failures=len(run.expectedFailures), unexpected_successes=len(run.unexpectedSuccesses))), encoding='utf-8')
raise SystemExit(0 if run.wasSuccessful() else 1)
'''
        execution = json.loads(execute({'language': 'python', 'code': code, 'cwd': str(project),
                                        'timeout': args.get('timeout', 60)}))
        counts = json.loads(receipt.read_text(encoding='utf-8')) if receipt.exists() else {'tests_run': 0}
    after = python_snapshot(project)
    passed = (execution['exit_code'] == 0 and not execution['timed_out'] and before == after
              and counts['tests_run'] > 0 and not any(counts.get(k, 0) for k in
              ('failures', 'errors', 'skipped', 'expected_failures', 'unexpected_successes')))
    key = uuid.uuid4().hex
    evidence = dict(project=str(project), snapshot=after, passed=passed,
                    timed_out=execution['timed_out'], exit_code=execution['exit_code'],
                    source_changed=before != after, **counts)
    with _LOCK:
        _RECEIPTS[key] = evidence
        while len(_RECEIPTS) > 64:
            _RECEIPTS.popitem(last=False)
    visible_counts = {k:v for k,v in counts.items() if k != 'tested_files'}
    return result(dict(receipt_id=key, project=str(project), passed=passed,
                       source_changed=before != after, **visible_counts, **execution))
