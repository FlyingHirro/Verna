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

SCHEMA = schema('run_tests', 'Run saved Python unittest or Node.js tests. Tracks source/config/document hashes and files exercised or inspected by tests. Zero tests, failures, errors, skips or source changes do not pass. Requires confirmation.', {
    'runner': prop(enum=['python', 'node'], description='Default python. node uses the native Node test runner with measured JUnit results and V8 coverage.'),
    'project': prop(description="Project directory containing the implementation. Use '.' for the current project."),
    'start_dir': prop(description="Test directory relative to project. Default 'tests'. Use '.' when test*.py files are in the project root."),
    'pattern': prop(description='Test filename glob, default test*.py.'),
    'timeout': prop('number', minimum=1, maximum=1800, description='Seconds; default 600.'),
}, ['project'])


def run(args):
    project = Path(args['project']).resolve(strict=True)
    start = (project / args.get('start_dir', 'tests')).resolve()
    if not start.exists():
        raise ValueError("Test directory does not exist. Use start_dir='.' for tests in the project root, or the actual test directory relative to project.")
    if not start.is_relative_to(project) or not project.is_dir() or not start.is_dir():
        raise ValueError('Test directory must be inside the project')
    before = python_snapshot(project)
    runner = args.get('runner', 'python')
    if runner not in {'python', 'node'}:raise ValueError('runner must be python or node')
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
def audit(event, args):
    if event == 'open' and isinstance(args[0], (str, bytes)):
        filename = os.path.abspath(os.fsdecode(args[0]))
        mode = args[1]
        if filename in sources and not filename.endswith('.py') and (mode is None or not any(c in mode for c in 'wax+')):
            called.add(filename)
sys.addaudithook(audit)
try:
    suite = unittest.defaultTestLoader.discover({str(start)!r}, pattern={args.get('pattern', 'test*.py')!r})
    run = unittest.TextTestRunner(verbosity=2).run(suite)
finally:
    sys.setprofile(None)
Path({str(receipt)!r}).write_text(json.dumps(dict(tested_files=sorted(called), tests_run=run.testsRun, failures=len(run.failures), errors=len(run.errors), skipped=len(run.skipped), expected_failures=len(run.expectedFailures), unexpected_successes=len(run.unexpectedSuccesses))), encoding='utf-8')
raise SystemExit(0 if run.wasSuccessful() else 1)
'''
        if runner == 'node':
            tests = sorted(start.rglob(args.get('pattern', 'test*.js')))
            if len(tests)>512:raise ValueError('Limit Node test selection to 512 files')
            reader=Path(temp)/'read-evidence.cjs'
            reader.write_text('''const fs=require('node:fs'), path=require('node:path'), {fileURLToPath}=require('node:url');
const names=new Set('''+json.dumps(list(before))+'''), reads=new Set();
function track(file){try{const name=path.resolve(file instanceof URL?fileURLToPath(file):String(file));if(names.has(name))reads.add(name);}catch{}}
for(const key of ['readFileSync','readFile','createReadStream']){const original=fs[key];fs[key]=function(file,...args){track(file);return original.call(this,file,...args);};}
const original=fs.promises.readFile.bind(fs.promises);fs.promises.readFile=(file,...args)=>{track(file);return original(file,...args);};
process.on('exit',()=>fs.writeFileSync('''+json.dumps(str(Path(temp)/'reads-'))+'''+process.pid+'.json',JSON.stringify([...reads])));
''',encoding='utf-8')
            code = f'''import json,os,subprocess,sys
from pathlib import Path
from urllib.parse import urlparse,unquote
from xml.etree import ElementTree as ET
tests={list(map(str, tests))!r}
coverage=Path({str(Path(temp)/'coverage')!r});coverage.mkdir()
env=dict(os.environ,NODE_V8_COVERAGE=str(coverage))
if not tests:raise SystemExit('No Node tests matched')
run=subprocess.run(['node','--require',{str(reader)!r},'--test','--test-reporter=junit',*tests],capture_output=True,text=True,env=env)
print(run.stdout);print(run.stderr,file=sys.stderr)
cases=ET.fromstring(run.stdout).findall('.//testcase')
called=set()
for file in coverage.glob('*.json'):
    for item in json.loads(file.read_text(encoding='utf-8'))['result']:
        url=urlparse(item['url'])
        if url.scheme=='file' and any(r['count']>0 for fn in item['functions'] for r in fn['ranges']):
            path=unquote(url.path)
            if os.name=='nt' and path.startswith('/'):path=path[1:]
            called.add(str(Path(path).resolve()))
counts=dict(tested_files=sorted(called),tests_run=len(cases),failures=sum(c.find('failure') is not None for c in cases),errors=sum(c.find('error') is not None for c in cases),skipped=sum(c.find('skipped') is not None for c in cases))
for file in Path({str(temp)!r}).glob('reads-*.json'):
    called.update(json.loads(file.read_text(encoding='utf-8')))
counts['tested_files']=sorted(called)
Path({str(receipt)!r}).write_text(json.dumps(counts),encoding='utf-8')
raise SystemExit(run.returncode)
'''
        execution = json.loads(execute({'language': 'python', 'code': code, 'cwd': str(project),
                                        'timeout': args.get('timeout', 600)}, foreground=None))
        counts = json.loads(receipt.read_text(encoding='utf-8')) if receipt.exists() else {'tests_run': 0}
    after = python_snapshot(project)
    passed = (execution['exit_code'] == 0 and not execution['timed_out'] and before == after
              and counts['tests_run'] > 0 and not any(counts.get(k, 0) for k in
              ('failures', 'errors', 'skipped', 'expected_failures', 'unexpected_successes')))
    key = uuid.uuid4().hex
    evidence = dict(project=str(project), snapshot=after, runner=runner, passed=passed,
                    timed_out=execution['timed_out'], exit_code=execution['exit_code'],
                    source_changed=before != after, **counts)
    with _LOCK:
        _RECEIPTS[key] = evidence
        while len(_RECEIPTS) > 64:
            _RECEIPTS.popitem(last=False)
    visible_counts = {k:v for k,v in counts.items() if k != 'tested_files'}
    return result(dict(receipt_id=key, project=str(project), passed=passed,
                       source_changed=before != after, **visible_counts, **execution))
