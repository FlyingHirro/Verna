"""Night shift: replay the user's own finished tasks against the current harness.

``/keep [note]`` (the full-screen app) saves the conversation's last finished task as a case in
DATA_DIR/replays/cases/<id>/case.json: the request, the session folder, the commit to start from,
the files the task changed (the evidence ledger on the task record) and a grader (the project's
test command plus the final content hashes of those files).

``verna --replay [--limit N] [--case ID]`` runs every case in a temporary git worktree at its
commit through a runner (by default a write-restricted worker with its own data directory),
runs the grader there, removes the worktree and writes DATA_DIR/replays/reports/<time>.json.
The home screen shows the newest report's summary once.
"""
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

from tools import toolkit_support

FINISHED = ('completed', 'incomplete')  # A turn that ran to its end (not cancelled, failed or cut off by a crash).
CASE_TIMEOUT = 900       # Seconds the harness gets per case.
GRADER_TIMEOUT = 600     # Seconds the test command gets.
GIT_TIMEOUT = 60
PYTEST = 'python -m pytest -q'
UNITTEST = 'python -m unittest discover -s tests'
NPM = 'npm test'
NPM_DEFAULT_TEST = 'no test specified'
CACHE_PARTS = frozenset({'__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache'})
LOCATION_KEYS = ('path', 'destination', 'cwd', 'project', 'folder', 'reference_path', 'output_path',
                 'salvar_em', 'arquivo_referencia')
COMMAND_TOOLS = frozenset({'run_command', 'execute_code', 'run_tests'})  # Default to the session folder.
SUMMARY_ROWS = 15
TASK_NAME = 'Verna night shift'
APP_ROOT = Path(__file__).resolve().parent.parent


class KeepError(ValueError):
    """Why a task cannot be kept (shown to the user as is)."""


# --- paths and git --------------------------------------------------------------------------

def replays_dir(root=None) -> Path:
    return Path(root) if root is not None else Path(toolkit_support.DATA_DIR) / 'replays'


def _git(folder, *args, timeout=GIT_TIMEOUT):
    return subprocess.run(['git', '-C', str(folder), *args], capture_output=True, text=True,
                          encoding='utf-8', errors='replace', timeout=timeout, stdin=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def _git_out(folder, *args):
    """stdout of a git command, or None when it failed or git is missing."""
    try:
        proc = _git(folder, *args)
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout.strip() if proc.returncode == 0 else None


def repo_root(folder):
    top = _git_out(folder, 'rev-parse', '--show-toplevel')
    return Path(top).resolve() if top else None


def harness_revision():
    """HEAD of the Verna app folder and whether its tree has uncommitted changes."""
    head = _git_out(APP_ROOT, 'rev-parse', 'HEAD')
    status = _git_out(APP_ROOT, 'status', '--porcelain', '--untracked-files=no')
    return head, (bool(status) if status is not None else None)


def _dirty_paths(repo):
    """Repo-relative paths that differ from HEAD (untracked files listed one by one), caches left out."""
    try:
        proc = _git(repo, 'status', '--porcelain=v1', '-z', '--untracked-files=all')
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode:
        return None
    entries, paths = proc.stdout.split('\0'), []
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        if entry[0] in 'RC':
            if entry[0] == 'R':
                paths.append(entries[index])
            index += 1
        path = entry[3:]
        if not entry.startswith('??') or not (CACHE_PARTS & set(Path(path).parts) or path.endswith('.pyc')):
            paths.append(path)
    return paths


def _key(relative):
    return os.path.normcase(str(relative).replace('\\', '/'))


def _relative(path, repo):
    """``path`` as a repo-relative posix path, or None when it is outside ``repo``."""
    try:
        relative = os.path.relpath(Path(path).resolve(), repo)
    except (ValueError, OSError):
        return None
    if relative == '.' or relative.startswith('..') or os.path.isabs(relative):
        return None
    return Path(relative).as_posix()


def file_hash(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


# --- the grader -----------------------------------------------------------------------------

def _read(path):
    try:
        return path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return ''


def _python_tests(folder):
    tests = folder / 'tests'
    return sorted(tests.rglob('test*.py'))[:200] if tests.is_dir() else []


def _uses_pytest(folder, tests):
    if (folder / 'pytest.ini').is_file() or (folder / 'conftest.py').is_file() or (folder / 'tests' / 'conftest.py').is_file():
        return True
    if '[tool.pytest' in _read(folder / 'pyproject.toml') or '[tool:pytest]' in _read(folder / 'setup.cfg') \
            or '[pytest]' in _read(folder / 'tox.ini'):
        return True
    return any('import pytest' in _read(path) or 'from pytest' in _read(path) for path in tests[:50])


def _npm_test(folder):
    try:
        data = json.loads(_read(folder / 'package.json') or 'null')
    except ValueError:
        return False
    script = ((data or {}).get('scripts') or {}).get('test') if isinstance(data, dict) else None
    return isinstance(script, str) and bool(script.strip()) and NPM_DEFAULT_TEST not in script


def detect_grader(folder):
    """The project's test command: pytest when it is configured or used, else unittest over tests/,
    else ``npm test`` when package.json has a real test script; None when there is none."""
    folder = Path(folder)
    tests = _python_tests(folder)
    if _uses_pytest(folder, tests):
        return PYTEST
    if tests:
        return UNITTEST
    if _npm_test(folder):
        return NPM
    return None


def _project_python(folder):
    for relative in ('.venv/Scripts/python.exe', '.venv/bin/python', 'venv/Scripts/python.exe', 'venv/bin/python'):
        candidate = Path(folder) / relative
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def grader_argv(command, project_folder):
    """The test command as argv: ``python`` is the project's .venv interpreter (else this one)."""
    argv = shlex.split(command)
    if argv and argv[0] == 'python':
        argv[0] = _project_python(project_folder)
    elif argv and argv[0] == 'npm':
        argv[0] = shutil.which('npm') or 'npm'
    return argv


# --- keeping a case -------------------------------------------------------------------------

def last_finished_task(conversation_id):
    """The conversation's most recently started task that ran to its end (None when there is none)."""
    from tools import workspace_store
    if isinstance(conversation_id, str) and conversation_id.isdigit():
        conversation_id = int(conversation_id)  # Records hold the engine's integer id.
    if conversation_id is None:
        return None
    # Newest by start, not by `updated` (any later event or undo bumps that).
    found = workspace_store.listing('task', limit=200, conversation_id=conversation_id, status=set(FINISHED))
    return max(found, key=lambda task: task.get('started') or 0) if found else None


def load_cases(root=None):
    """Every kept case, oldest first (ids start with the time they were kept)."""
    folder = replays_dir(root) / 'cases'
    cases = []
    for path in sorted(folder.glob('*/case.json')) if folder.is_dir() else ():
        try:
            case = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if isinstance(case, dict) and case.get('id'):
            cases.append(case)
    return cases


def _start_commit(repo, task, changed):
    """(commit, reliable): HEAD is the start commit when nothing was committed since the task
    started and the only uncommitted changes are the task's own; otherwise HEAD, marked uncertain."""
    head = _git_out(repo, 'rev-parse', 'HEAD')
    if not head:
        raise KeepError(f'{repo} has no commits yet; commit the project first, then /keep the next task.')
    committed = _git_out(repo, 'log', '-1', '--format=%ct', 'HEAD')
    started = task.get('started')
    dirty = _dirty_paths(repo)
    reliable = (isinstance(started, (int, float)) and committed is not None and committed.isdigit()
                and int(committed) <= started and dirty is not None
                and {_key(p) for p in dirty} <= {_key(p) for p in changed})
    return head, bool(reliable)


def keep_case(conversation_id, folder, note='', root=None):
    """Save the conversation's last finished task as a replay case; returns the case."""
    folder = Path(folder).resolve()
    repo = repo_root(folder)
    if repo is None:
        raise KeepError(f'{folder} is not a git repository; a replay starts from a commit. '
                        'Run git init and commit, then /keep the next task.')
    task = last_finished_task(conversation_id)
    if task is None:
        raise KeepError('No finished task in this conversation yet; /keep saves the last one once it ends.')
    for case in load_cases(root):
        if case.get('task_id') == task.get('id'):
            raise KeepError(f"This task is already kept as case {case['id']}.")
    ledger = task.get('ledger') if isinstance(task.get('ledger'), dict) else {}
    changed = []
    for path in ledger.get('files_changed') or []:
        path = Path(path) if Path(path).is_absolute() else folder / path
        relative = _relative(path, repo)
        if relative and relative not in changed:
            changed.append(relative)
    if not changed:
        raise KeepError('The last finished task changed no files in this repository; there is nothing to grade.')
    command = detect_grader(folder)
    if command is None:
        raise KeepError(f'No test command found in {folder} (pytest, tests/ for unittest, or a package.json '
                        'test script); the replay needs one to grade the result.')
    commit, reliable = _start_commit(repo, task, changed)
    case_id = time.strftime('%Y%m%d-%H%M%S') + '-' + str(task.get('id') or 'task')[:6]
    subfolder = _relative(folder, repo) or ''
    case = {
        'id': case_id, 'kept': time.time(), 'note': str(note or '').strip(),
        'request': str(task.get('objective') or ''), 'task_id': task.get('id'),
        'conversation_id': conversation_id, 'task_status': task.get('status'),
        'autonomous': bool(task.get('autonomous')), 'thinking': task.get('thinking'),
        'repo': str(repo), 'folder': str(folder), 'subfolder': subfolder,
        'commit': commit, 'head': commit, 'start_commit_reliable': reliable,
        'files_changed': changed,
        'baseline': {'commands': ledger.get('commands'), 'failed_commands': ledger.get('failed_commands'),
                     'files_changed': len(changed)},
        'grader': {'command': command, 'hashes': {path: file_hash(repo / path) for path in changed}},
    }
    target = replays_dir(root) / 'cases' / case_id
    target.mkdir(parents=True, exist_ok=True)
    (target / 'case.json').write_text(json.dumps(case, indent=2, ensure_ascii=False), encoding='utf-8')
    return case


def keep_command(conversation_id, folder, note='', root=None):
    """``/keep``: what to tell the user (the refusal reason when the task cannot be kept)."""
    try:
        case = keep_case(conversation_id, folder, note, root)
    except KeepError as exc:
        return f'Not kept: {exc}'
    files = len(case['files_changed'])
    lines = [f"Kept case {case['id']}: {_excerpt(case['request'], 70)}",
             f"  start {case['commit'][:10]} · {files} file{'s' if files != 1 else ''} changed · "
             f"grader: {case['grader']['command']}"]
    if not case['start_commit_reliable']:
        lines.append('  The commit the task started from is not certain (commits or other changes since): '
                     'the replay starts at the current HEAD.')
    lines.append('  It runs with the next verna --replay.')
    return '\n'.join(lines)


# --- replaying ------------------------------------------------------------------------------

def _inside(root, value):
    try:
        path = Path(str(value)).expanduser()
        return (path if path.is_absolute() else root / path).resolve().is_relative_to(root)
    except (OSError, ValueError, TypeError):
        return False


def worktree_confirm(folder):
    """Approve an action only when every place it names is inside ``folder`` (and it names one;
    commands without a working folder run in the session folder, the worktree)."""
    root = Path(folder).resolve()

    def confirm(name, args):
        if not isinstance(args, dict):
            return False
        places = [args[key] for key in LOCATION_KEYS if isinstance(args.get(key), str) and args[key].strip()]
        for key in ('paths', 'files'):
            if isinstance(args.get(key), list):
                places += [value for value in args[key] if isinstance(value, str)]
        if not places and name not in COMMAND_TOOLS:
            return False
        return all(_inside(root, place) for place in places)

    return confirm


def core_runner(case, folder, timeout):
    """Run the case's request through a fresh ``VernaCore`` in ``folder``: nothing persisted,
    approvals only inside the worktree, the whole turn under one deadline."""
    from App.verna_core import VernaCore
    from tools import execution_control as execution, tool_result
    stats = {'rounds': 0, 'output_tokens': None, 'tool_failures': 0, 'status': None}

    def on_result(_name, raw):
        if not tool_result.normalize(raw).get('ok'):
            stats['tool_failures'] += 1

    core = VernaCore(None, persistir=False, nivel_thinking=case.get('thinking'), on_tool_result=on_result,
                     confirm=worktree_confirm(folder), permission_level='ask')
    core._session_folder = str(folder)
    request = core._consultar_com_recuperacao

    def counted(*args, **kwargs):  # One call per model round; eval_count is its output tokens.
        body = request(*args, **kwargs)
        stats['rounds'] += 1
        count = body.get('eval_count') if isinstance(body, dict) else None
        if isinstance(count, int):
            stats['output_tokens'] = (stats['output_tokens'] or 0) + count
        return body

    core._consultar_com_recuperacao = counted
    send = core.enviar_mensagem_autonoma if case.get('autonomous') else core.enviar_mensagem
    with execution.scope(execution.ExecutionControl(timeout=timeout)):
        send(case['request'])
    outcome = getattr(core, '_turn_outcome', None) or {}
    stats.update(status=outcome.get('status'), verification=outcome.get('verification'))
    return stats


def _remove_tree(path):
    def retry(function, target, _error):
        try:
            os.chmod(target, 0o700)
            function(target)
        except OSError:
            pass
    shutil.rmtree(path, onexc=retry)


def _tail(text, limit=2000):
    text = str(text or '')
    return text[-limit:]


def _delta(tree, commit):
    paths = _dirty_paths(tree)
    if paths is None or _git_out(tree, 'rev-parse', 'HEAD') != commit:
        raise ValueError('Replay HEAD changed or worktree status is unavailable.')
    delta = {}
    for name in paths:
        path = tree / name
        if path.is_symlink() or not _inside(tree.resolve(), path):
            raise ValueError('Unverifiable replay path: ' + name)
        delta[name] = (file_hash(path), path.stat().st_mode if path.exists() else None)
    return delta


def replay_case(case, runner, timeout=CASE_TIMEOUT):
    """Replay one case; the result row of the report."""
    result = {'case': case.get('id'), 'request': _excerpt(case.get('request'), 120), 'passed': False,
              'seconds': 0.0, 'rounds': None, 'output_tokens': None, 'tool_failures': None,
              'status': None, 'grader_exit': None, 'same_files': None, 'baseline': None, 'error': None,
              'verdict': 'error', 'tests_passed': None, 'tests_run': None}
    started = time.monotonic()
    if not case.get('repo') or not case.get('commit'):
        result['error'] = 'The case names no repository or commit; keep the task again.'
        return result
    repo = Path(case['repo'])
    temp = Path(tempfile.mkdtemp(prefix='verna-replay-'))
    tree = temp / 'tree'
    try:
        try:
            added = _git(repo, 'worktree', 'add', '--detach', str(tree), str(case.get('commit')))
        except (OSError, subprocess.SubprocessError) as exc:
            added = None
            result['error'] = f'Could not create the worktree: {exc}'
        if added is not None and added.returncode:
            result['error'] = f'Could not create the worktree at {str(case.get("commit"))[:10]}: {added.stderr.strip()}'
        if result['error']:
            return result
        folder = tree / case['subfolder'] if case.get('subfolder') else tree
        grader = case.get('grader') or {}
        hashes = grader.get('hashes') or {}
        if not _inside(tree.resolve(), folder) or any(not _inside(tree.resolve(), tree / name) for name in hashes):
            raise ValueError('Case paths must be inside the worktree.')
        initial = {path: file_hash(tree / path) for path in hashes}
        try:
            stats = runner(case, folder, timeout) or {}
        except Exception as exc:  # The harness crashed: still grade what it left.
            stats = {}
            result['error'] = f'{type(exc).__name__}: {exc}'
        for key in ('rounds', 'output_tokens', 'tool_failures', 'status', 'verification'):
            if key in stats:
                result[key] = stats[key]
        if isinstance(case.get('baseline'), dict):
            result['baseline'] = case['baseline']
        before_grader = _delta(tree, case['commit'])
        result['unexpected_paths'] = sorted(before_grader.keys() - hashes.keys())
        final = {path: file_hash(tree / path) for path in hashes}
        result['same_files'] = bool(hashes) and final == hashes and not result['unexpected_paths']
        result['changed_targets'] = initial != final
        argv = grader_argv(grader.get('command') or '', case.get('folder') or folder)
        if not argv:
            result['error'] = result['error'] or 'The case has no test command.'
            return result
        try:
            from App.replay_worker import isolated_process, run as isolated_runner
            if runner is isolated_runner:
                if result['error']:
                    return result
                proc = isolated_process(argv, folder, GRADER_TIMEOUT)
            else:  # Explicit injected runners in deterministic tests use their own controlled fixture.
                proc = subprocess.run(argv, cwd=folder, capture_output=True, text=True, encoding='utf-8',
                                      errors='replace', timeout=GRADER_TIMEOUT, stdin=subprocess.DEVNULL,
                                      env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'},
                                      creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            after_grader = _delta(tree, case['commit'])
            result['grader_changes'] = sorted(p for p in before_grader.keys() | after_grader.keys()
                                              if before_grader.get(p) != after_grader.get(p))
            result['same_files'] = (result['same_files'] and not result['grader_changes']
                                    and final == {p: file_hash(tree / p) for p in hashes})
            result['grader_exit'] = proc.returncode
            from tools.test_receipts import parse_counts, execution_evidence
            output = proc.stdout + '\n' + proc.stderr
            count, failures = parse_counts(output)
            result['tests_run'] = count
            result['tests_passed'] = proc.returncode == 0 and execution_evidence(output, count, failures)
            # A green suite alone does not prove the feature. Without an independent
            # task-specific check, different solutions need review, not a failing grade.
            if result['error']:
                result['verdict'] = 'error'
            elif result['status'] != 'completed' or proc.returncode or failures:
                result['verdict'] = 'failed'
            elif (not result['tests_passed'] or not result['same_files'] or not result['changed_targets']
                  or result.get('verification') == 'unverified'
                  or not case.get('start_commit_reliable', False)
                  or case.get('task_status', 'completed') != 'completed'):
                result['verdict'] = 'inconclusive'
            else:
                result['verdict'] = 'passed'
                result['passed'] = True
            if proc.returncode:
                result['grader_output'] = _tail(proc.stdout + proc.stderr)
        except subprocess.TimeoutExpired:
            result['error'] = result['error'] or f'The test command ran over {GRADER_TIMEOUT} s.'
        except (OSError, ValueError, RuntimeError) as exc:
            result['error'] = result['error'] or f'Could not run the test command: {exc}'
        return result
    except (OSError, ValueError) as exc:
        result['error'] = result['error'] or f'Could not inspect the replay: {exc}'
        return result
    finally:
        result['seconds'] = round(time.monotonic() - started, 3)
        try:
            _git(repo, 'worktree', 'remove', '--force', str(tree))
        except (OSError, subprocess.SubprocessError):
            pass
        _remove_tree(temp)
        try:
            _git(repo, 'worktree', 'prune')
        except (OSError, subprocess.SubprocessError):
            pass


def _write_report(report, root):
    folder = replays_dir(root) / 'reports'
    folder.mkdir(parents=True, exist_ok=True)
    stem = datetime.fromisoformat(report['started']).strftime('%Y%m%d-%H%M%S')
    path, index = folder / f'{stem}.json', 1
    while path.exists():
        path, index = folder / f'{stem}-{index}.json', index + 1
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
    return path


def _reports(root):
    folder = replays_dir(root) / 'reports'
    return sorted(folder.glob('*.json')) if folder.is_dir() else []


def _load(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get('summary'), dict) else None


def run_replay(limit=None, case_id=None, runner=None, root=None, out=None, timeout=CASE_TIMEOUT):
    """Replay the kept cases (newest ``limit`` of them, or the one ``case_id``); writes and returns
    the report. KeyError when ``case_id`` is not a kept case."""
    out = out or (lambda text: print(text, end=''))
    from App.replay_worker import run as isolated_runner
    runner = runner or isolated_runner
    cases = load_cases(root)
    if case_id is not None:
        cases = [case for case in cases if case['id'] == case_id]
        if not cases:
            raise KeyError(case_id)
    elif limit is not None:
        cases = cases[-max(0, int(limit)):] if limit > 0 else []
    previous_path = (_reports(root) or [None])[-1]
    revision, dirty = harness_revision()
    report = {'started': datetime.now().isoformat(timespec='seconds'), 'harness_revision': revision,
              'harness_dirty': dirty, 'cases': []}
    for case in cases:
        report['cases'].append(replay_case(case, runner, timeout))
    rows = report['cases']
    tokens = [row['output_tokens'] for row in rows if isinstance(row.get('output_tokens'), int)]
    report['finished'] = datetime.now().isoformat(timespec='seconds')
    rounds = [row['rounds'] for row in rows if isinstance(row.get('rounds'), int)]
    failures = [row['tool_failures'] for row in rows if isinstance(row.get('tool_failures'), int)]
    report['summary'] = {'inconclusive': sum(row['verdict'] == 'inconclusive' for row in rows),
                         'errors': sum(row['verdict'] == 'error' for row in rows),
                         'passed': sum(bool(row['passed']) for row in rows), 'total': len(rows),
                         'seconds': round(sum(row['seconds'] for row in rows), 3),
                         'output_tokens': sum(tokens) if tokens else None,
                         'rounds': sum(rounds) if rounds else None,
                         'tool_failures': sum(failures) if failures else None}
    path = _write_report(report, root)
    out(_screen(report, _load(previous_path) if previous_path else None, path))
    return report


# --- text -----------------------------------------------------------------------------------

def _excerpt(text, limit):
    text = ' '.join(str(text or '').split())
    return text if len(text) <= limit else text[:limit - 1] + '…'


def compact(count):
    if count >= 1_000_000:
        return f'{count / 1_000_000:.1f}M'
    if count >= 1000:
        return f'{count / 1000:.1f}k'
    return str(count)


def _day(report):
    try:
        return datetime.fromisoformat(str(report.get('started'))).date()
    except ValueError:
        return None


def _when(day, reference):
    if day is None or reference is None:
        return 'last time'
    if day == reference:
        return 'earlier today'
    if (reference - day).days == 1:
        return 'yesterday'
    return f'on {day.day} {day.strftime("%b")}'


def summary_line(report, previous=None):
    """'Night shift: 7/8 passed · 312 s · 41.2k out tokens (vs 7/8, 344 s yesterday)'."""
    summary = report['summary']
    line = f"Night shift: {summary['passed']}/{summary['total']} passed · {round(summary['seconds'])} s"
    if isinstance(summary.get('output_tokens'), int):
        line += f" · {compact(summary['output_tokens'])} out tokens"
    if previous:
        before = previous['summary']
        line += (f" (vs {before['passed']}/{before['total']}, {round(before['seconds'])} s "
                 f"{_when(_day(previous), _day(report))})")
    return line


def _screen(report, previous, path):
    """The one-screen summary ``verna --replay`` prints."""
    rows = report['cases']
    revision = (report.get('harness_revision') or 'unknown')[:10] + (' (uncommitted changes)' if report.get('harness_dirty') else '')
    lines = [f"Night shift · harness {revision} · {len(rows)} case{'s' if len(rows) != 1 else ''}"]
    if not rows:
        lines.append('  No kept cases yet: /keep a finished task in the Verna app first.')
    for row in rows[:SUMMARY_ROWS]:
        parts = [f"{row['seconds']:.0f} s"]
        if row.get('rounds') is not None:
            parts.append(f"{row['rounds']} rounds")
        if isinstance(row.get('output_tokens'), int):
            parts.append(f"{compact(row['output_tokens'])} out")
        if row.get('tool_failures'):
            parts.append(f"{row['tool_failures']} tool failures")
        baseline = row.get('baseline')
        if isinstance(baseline, dict) and isinstance(baseline.get('commands'), int):
            parts.append(f"kept task: {baseline['commands']} commands")
        if not row['passed']:
            parts.append(row.get('error') or f"runner {row.get('status')}, tests exit {row.get('grader_exit')}")
            if row['verdict'] == 'inconclusive':
                parts.append('check test execution and saved task outputs')
        label = {'passed': 'PASS', 'failed': 'FAIL', 'error': 'ERROR', 'inconclusive': 'INCONCLUSIVE'}[row['verdict']]
        lines.append(f"  {label}  {row['case']}  {' · '.join(parts)}  "
                     f"{_excerpt(row.get('request'), 50)}")
    if len(rows) > SUMMARY_ROWS:
        lines.append(f'  … {len(rows) - SUMMARY_ROWS} more in the report')
    lines.append(summary_line(report, previous))
    lines.append(f'Report: {path}')
    return '\n'.join(lines) + '\n'


def morning_line(root=None, seen=None):
    """(line, report name) for the newest report when it is newer than ``seen`` (the name last
    shown), else ('', None)."""
    reports = _reports(root)
    if not reports or (seen and reports[-1].stem <= str(seen)):
        return '', None
    latest = _load(reports[-1])
    if latest is None:
        return '', None
    previous = _load(reports[-2]) if len(reports) > 1 else None
    return summary_line(latest, previous), reports[-1].stem


def schtasks_command():
    """The Task Scheduler command that runs the night shift at 03:00 every day (never run by Verna)."""
    shim = APP_ROOT / 'bin' / 'verna.cmd'
    return f'schtasks /Create /TN "{TASK_NAME}" /SC DAILY /ST 03:00 /TR "\\"{shim}\\" --replay"'


def cron_line():
    """The crontab entry that runs the night shift at 03:00 every day on Linux (never added by Verna).
    cron starts with no stdin, so print mode never waits for piped input."""
    shim = APP_ROOT / 'bin' / 'verna'
    return f'0 3 * * * "{shim}" --replay >/dev/null 2>&1'


def main(limit=None, case_id=None, out=None, runner=None, root=None):
    """``verna --replay``: 0 once the report is written, 2 for an unknown case id."""
    out = out or sys.stdout
    try:
        run_replay(limit=limit, case_id=case_id, runner=runner, root=root, out=out.write)
    except KeyError:
        known = ', '.join(case['id'] for case in load_cases(root)) or 'none'
        print(f'verna: no kept case {case_id} (kept: {known}).', file=sys.stderr)
        return 2
    return 0
