"""Run Verna's unittest suite across several processes.

    .\\.venv\\Scripts\\python.exe bin\\parallel_tests.py              # every tests/test_*.py, one worker per CPU
    .\\.venv\\Scripts\\python.exe bin\\parallel_tests.py -j 4 test_engine test_tui_chat
    .\\.venv\\Scripts\\python.exe bin\\parallel_tests.py -p "test_tui_*.py"

Each test module runs whole in its own fresh ``python`` process, loaded exactly as
``python -m unittest discover -s tests -p <module>.py`` would load it, so module-level
patches and ``isolate_module`` behave as in a serial run. Modules that took longest last
time (``.cache/test-durations.json``) start first; without a record, TUI modules and then
the largest files go first. Standard library only.
"""
import argparse
import concurrent.futures
import fnmatch
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / 'tests'
DURATIONS = ROOT / '.cache' / 'test-durations.json'


# --- worker: runs inside the child process -------------------------------------------------

class _RecordingResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.passed = 0

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed += 1


def _worker(module, result_path):
    # Mirror `python -m unittest discover -s tests`: repository root first on sys.path, cwd = root.
    sys.path[0] = str(ROOT)
    os.chdir(ROOT)
    suite = unittest.TestLoader().discover(start_dir=str(TESTS), pattern=module + '.py')
    runner = unittest.TextTestRunner(stream=sys.stderr, verbosity=2, resultclass=_RecordingResult)
    result = runner.run(suite)

    def entries(pairs):
        return [{'id': test.id(), 'detail': detail} for test, detail in pairs]

    report = {
        'run': result.testsRun,
        'passed': result.passed,
        'failures': entries(result.failures),
        'errors': entries(result.errors),
        'skipped': len(result.skipped),
        'expected_failures': len(result.expectedFailures),
        'unexpected_successes': [test.id() for test in result.unexpectedSuccesses],
    }
    Path(result_path).write_text(json.dumps(report), encoding='utf-8')
    return 0 if result.wasSuccessful() else 1


# --- parent: schedules modules and prints the summary --------------------------------------

def _select_modules(names, pattern):
    available = sorted(path.stem for path in TESTS.glob('test_*.py'))
    if not names:
        return [m for m in available if fnmatch.fnmatch(m + '.py', pattern)]
    chosen = []
    for raw in names:
        name = Path(raw.replace('\\', '/')).name
        name = name[:-3] if name.endswith('.py') else name
        name = name.split('.')[-1] if name.startswith('tests.') else name
        matches = [m for m in available if fnmatch.fnmatch(m, name)]
        if not matches:
            sys.exit(f'no test module matches {raw!r}')
        chosen.extend(m for m in matches if m not in chosen)
    return chosen


def _load_durations():
    try:
        return json.loads(DURATIONS.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def _save_durations(durations, measured):
    durations.update(measured)
    try:
        DURATIONS.parent.mkdir(exist_ok=True)
        DURATIONS.write_text(json.dumps(durations, indent=1, sort_keys=True), encoding='utf-8')
    except OSError:
        pass


def _order(modules, durations):
    def key(module):
        if module in durations:
            return (0, -durations[module])
        # Unknown: TUI modules are the slow ones (1-6 min); otherwise bigger file, more tests.
        return (1, not module.startswith('test_tui_'), -(TESTS / (module + '.py')).stat().st_size)
    return sorted(modules, key=key)


class _Slots:
    """Hands each running module a worker number (1..j) for the report."""

    def __init__(self, count):
        self._free = list(range(count, 0, -1))
        self._lock = threading.Lock()

    def take(self):
        with self._lock:
            return self._free.pop()

    def give(self, slot):
        with self._lock:
            self._free.append(slot)


def _run_module(module, slots, workdir, timeout, procs, stopping, tmpdir):
    slot = slots.take()
    log_path = workdir / f'{module}.log'
    result_path = workdir / f'{module}.json'
    start = time.monotonic()
    outcome = {'module': module, 'worker': slot, 'log': str(log_path)}
    try:
        if stopping.is_set():
            outcome['crash'] = 'not started (interrupted)'
            return outcome
        # Tools only write inside HOME, so a /tmp TMPDIR makes temp-dir tests refuse;
        # on POSIX the scratch folder goes under home instead.
        env = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1',
                   TMPDIR=str(tmpdir))
        with open(log_path, 'wb') as log:
            proc = subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()), '--worker', module, str(result_path)],
                cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            procs.add(proc)
            try:
                code = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                code = None
            finally:
                procs.discard(proc)
        outcome['seconds'] = time.monotonic() - start
        outcome['exit'] = code
        if code is None:
            outcome['crash'] = f'killed after {timeout:.0f}s timeout'
        elif result_path.exists():
            outcome.update(json.loads(result_path.read_text(encoding='utf-8')))
        else:
            outcome['crash'] = f'worker exited {code} without a result'
        return outcome
    finally:
        slots.give(slot)


def _tail(path, lines=40):
    try:
        text = Path(path).read_text(encoding='utf-8', errors='replace')
    except OSError:
        return ''
    return '\n'.join(text.splitlines()[-lines:])


def main(argv=None):
    parser = argparse.ArgumentParser(description='Run tests/test_*.py modules in parallel processes.')
    parser.add_argument('modules', nargs='*',
                        help='modules to run: test_engine, tests/test_engine.py, tests.test_engine or a glob like "test_tui_*"')
    parser.add_argument('-j', '--jobs', type=int, default=os.cpu_count() or 1,
                        help='worker processes (default: CPU count, %(default)s here)')
    parser.add_argument('-p', '--pattern', default='test_*.py',
                        help='file pattern when no modules are named (default: %(default)s)')
    parser.add_argument('--timeout', type=float, default=1800,
                        help='seconds before a module is killed and reported (default: %(default)s)')
    parser.add_argument('-v', '--verbose', action='store_true', help='print full tracebacks for each failure')
    parser.add_argument('--keep-logs', action='store_true', help='keep the per-module logs folder after a clean run')
    parser.add_argument('--worker', nargs=2, metavar=('MODULE', 'RESULT'), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.worker:
        return _worker(*args.worker)

    modules = _select_modules(args.modules, args.pattern)
    if not modules:
        sys.exit('no test modules selected')
    durations = _load_durations()
    ordered = _order(modules, durations)
    jobs = max(1, min(args.jobs, len(ordered)))
    workdir = Path(tempfile.mkdtemp(prefix='verna-parallel-tests-'))
    tmp_root = Path.home() / '.cache' / 'verna-parallel-tests'
    tmp_root.mkdir(parents=True, exist_ok=True)
    print(f'{len(ordered)} modules on {jobs} workers; logs in {workdir}', flush=True)

    slots, procs, stopping = _Slots(jobs), set(), threading.Event()
    outcomes = []
    wall = time.monotonic()
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=jobs)
    futures = [pool.submit(_run_module, m, slots, workdir, args.timeout, procs, stopping, tmp_root) for m in ordered]
    try:
        for done, future in enumerate(concurrent.futures.as_completed(futures), 1):
            o = future.result()
            outcomes.append(o)
            bad = len(o.get('failures', [])) + len(o.get('errors', []))
            status = o.get('crash') or (f'{bad} FAILED' if bad else 'ok')
            print(f'[{done:>3}/{len(ordered)}] w{o["worker"]:<2} {o["module"]:<40} '
                  f'{o.get("run", 0):>4} tests {o.get("seconds", 0):>6.1f}s  {status}', flush=True)
    except KeyboardInterrupt:
        stopping.set()
        for proc in list(procs):
            proc.kill()
        pool.shutdown(wait=True, cancel_futures=True)
        print('\ninterrupted; partial logs in', workdir)
        return 130
    pool.shutdown()
    wall = time.monotonic() - wall

    _save_durations(durations, {o['module']: round(o['seconds'], 1)
                                for o in outcomes if 'seconds' in o and 'crash' not in o})

    def total(key):
        return sum(o.get(key, 0) for o in outcomes)

    problems = []  # (kind, test id, outcome, detail)
    for o in sorted(outcomes, key=lambda o: o['module']):
        if 'crash' in o:
            problems.append(('CRASH', o['module'], o, o['crash'] + '\n' + _tail(o['log'])))
        for kind in ('failures', 'errors'):
            for entry in o.get(kind, []):
                problems.append(('FAIL' if kind == 'failures' else 'ERROR', entry['id'], o, entry['detail']))
        for test_id in o.get('unexpected_successes', []):
            problems.append(('UNEXPECTED SUCCESS', test_id, o, ''))

    print('\n' + '=' * 78)
    if problems:
        for kind, test_id, o, detail in problems:
            print(f'{kind}: {test_id}  [{o["module"]}, worker {o["worker"]}]')
            if args.verbose and detail:
                print('    ' + detail.rstrip().replace('\n', '\n    '))
        print('-' * 78)
    slowest = sorted((o for o in outcomes if 'seconds' in o), key=lambda o: -o['seconds'])[:5]
    print('slowest: ' + ', '.join(f'{o["module"]} {o["seconds"]:.0f}s' for o in slowest))
    print(f'Ran {total("run")} tests in {len(outcomes)} modules on {jobs} workers in {wall:.1f}s wall '
          f'({sum(o.get("seconds", 0) for o in outcomes):.0f}s of module time)')
    print(f'passed {total("passed")}, failures {sum(len(o.get("failures", [])) for o in outcomes)}, '
          f'errors {sum(len(o.get("errors", [])) for o in outcomes)}, skipped {total("skipped")}, '
          f'expected failures {total("expected_failures")}, '
          f'crashed modules {sum("crash" in o for o in outcomes)}')
    if problems:
        print(f'FAILED  (per-module logs in {workdir}; rerun one with '
              f'.\\.venv\\Scripts\\python.exe -m unittest discover -s tests -p <module>.py)')
        return 1
    print('OK')
    if not args.keep_logs:
        for path in workdir.iterdir():
            path.unlink()
        workdir.rmdir()
    shutil.rmtree(tmp_root, ignore_errors=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
