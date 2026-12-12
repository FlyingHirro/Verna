"""Test receipts from any recognised test command, and harness-checked expectations.

A receipt states what a real test run proved: the runner, whether it passed (exit code 0,
evidence of test execution, no failures) and the project's file hashes
when it ran, so a later edit makes it stale. It replaces "verification" by throwaway
scripts and no longer requires the unittest-only run_tests tool.
"""
import re
import shlex

# Program (+ subcommand) identities that run a project's test suite.
_RUNNERS = {'python -m pytest', 'python -m unittest', 'npm test', 'npm run test', 'pnpm test', 'pnpm run test',
            'yarn test', 'yarn run test', 'go test', 'cargo test', 'dotnet test', 'mvn test', 'gradle test',
            'gradlew test', 'deno test', 'bun test', 'node --test'}
_BARE_RUNNERS = {'pytest', 'jest', 'vitest', 'mocha'}


def test_runner(args):
    """The runner identity a run_command call invokes, or None (chained shell text never counts)."""
    from tools.permissions import command_identity  # lazy: permissions imports the registry
    args = args if isinstance(args, dict) else {}
    identity = command_identity(args)
    if not identity or ' ' in identity and any(mark in identity for mark in (';', '&', '|', '>')):
        return None
    argv = args.get('argv') if isinstance(args.get('argv'), list) else str(args.get('command') or '').split()
    no_run = {'-h', '--help', '-V', '--version', '--collect-only', '--co', '--dry-run', '--dryRun',
              '--listTests', '--list-tests', '--list', '-list', '--no-run', '--collectonly', '--setup-only',
              '--fixtures', '--fixtures-per-test', '--setup-plan'}
    if any(str(arg).strip('"\'').split('=')[0] in no_run for arg in argv[1:]):
        return None
    if identity in _RUNNERS:
        return identity
    program = identity.split()[0]
    if program in _BARE_RUNNERS:
        return program
    if program == 'node' and '--test' in argv:
        return 'node --test'
    if program in {'npm', 'pnpm', 'yarn'} and argv[1:3] == ['run', 'test']:
        return f'{program} run test'
    return None


def suite_scope(args, runner):
    """Conservative recognition. A selector, custom path or unknown option narrows scope."""
    try:
        tokens = args.get('argv') or shlex.split(args.get('command', ''))
    except ValueError:
        return 'selected'
    rest = [s for s in tokens[1:] if s not in ('-q', '-v', '--verbose', '--quiet')]
    if runner == 'python -m unittest':
        full = rest in (['-m', 'unittest', 'discover'], ['-m', 'unittest', 'discover', '-s', 'tests'],
                        ['-m', 'unittest'])
    elif runner == 'go test':
        full = rest == ['test', './...']
    else:
        full = rest == runner.split()[1:]
    return 'suite' if full else 'selected'


def _int(value):
    return int(value) if value is not None else 0


def parse_counts(output):
    """(tests run, failures + errors) from common runner summaries, or (None, None)."""
    text = str(output or '')
    match = re.search(r'Ran (\d+) tests? in', text)  # unittest
    if match:
        failed = re.search(r'FAILED \(([^)]*)\)', text)
        bad = sum(int(n) for n in re.findall(r'(?:failures|errors)=(\d+)', failed.group(1))) if failed else 0
        skipped = re.search(r'\bskipped=(\d+)', text[match.end():])
        return max(0, int(match.group(1)) - (_int(skipped.group(1)) if skipped else 0)), bad
    match = re.search(r'Tests:\s+(?:(\d+) failed, )?(?:\d+ skipped, )?(?:(\d+) passed, )?(\d+) total', text)  # jest/vitest
    if match:
        return _int(match.group(2)) + _int(match.group(1)), _int(match.group(1))
    totals = re.findall(r'test result: \w+\. (\d+) passed; (\d+) failed', text)  # cargo, multiple crates
    if totals:
        return sum(int(a) + int(b) for a, b in totals), sum(int(b) for _, b in totals)
    match = re.search(r'(?:#|ℹ) tests (\d+).*?(?:#|ℹ) pass (\d+).*?(?:#|ℹ) fail (\d+)', text, re.S)
    if match:
        return int(match.group(2)) + int(match.group(3)), int(match.group(3))
    match = re.search(r'Tests run: (\d+), Failures: (\d+), Errors: (\d+), Skipped: (\d+)', text)
    if match:
        return int(match.group(1)) - int(match.group(4)), int(match.group(2)) + int(match.group(3))
    match = re.search(r'Failed:\s*(\d+),\s*Passed:\s*(\d+)', text)  # dotnet
    if match:
        return int(match.group(1)) + int(match.group(2)), int(match.group(1))
    tail = text[-4000:]
    passed = re.findall(r'(\d+) passed', tail)
    failed = re.findall(r'(\d+) failed', tail)
    errors = re.findall(r'(\d+) errors?\b', tail)
    if passed or failed:  # pytest summary line
        bad = (int(failed[-1]) if failed else 0) + (int(errors[-1]) if errors else 0)
        return (int(passed[-1]) if passed else 0) + bad, bad
    return None, None


def execution_evidence(output, tests_run, failures):
    """Zero exit alone also describes help, collection and empty suites."""
    if failures or tests_run == 0 or re.search(r'(?m)^not ok \d+', output):
        return False
    if tests_run is not None:
        return True
    # TAP can omit the plan. Go reports passing packages without a test count.
    return bool(re.search(r'(?m)^ok \d+ - (?!.*# (?:SKIP|TODO)).+', output)
                or re.search(r'(?m)^ok\s+\S+\s+(?:[\d.]+s|\(cached\))\s*$', output))


def receipt(runner, project, report, before, after, *, scope="selected"):
    """A receipt for one finished test command; passed only if nothing changed while it ran."""
    output = f"{report.get('stdout') or ''}\n{report.get('stderr') or ''}"
    tests_run, failures = parse_counts(output)
    confirmed = execution_evidence(output, tests_run, failures)
    passed = (report.get('exit_code') == 0 and not report.get('timed_out') and before == after
              and not report.get('output_lost') and not report.get('terminated') and not report.get('cancelled')
              and confirmed)
    return {'project': project, 'runner': runner, 'passed': bool(passed), 'tests_run': tests_run,
            'failures': failures, 'snapshot': after, 'scope': scope,
            'execution_confirmed': confirmed}


def check_expect(expect, report):
    """(met, [unmet descriptions]) for an `expect` clause against a command report."""
    if not isinstance(expect, dict) or not expect:
        return True, []
    output = f"{report.get('stdout') or ''}\n{report.get('stderr') or ''}"
    failed = []
    if report.get('output_lost') and {'contains', 'not_contains', 'tests_pass'}.intersection(expect):
        failed.append('part of the command output was lost')
    if 'exit_code' in expect and report.get('exit_code') != expect['exit_code']:
        failed.append(f"exit code {report.get('exit_code')} (expected {expect['exit_code']})")
    if isinstance(expect.get('contains'), str) and expect['contains'] not in output:
        failed.append(f"output does not contain {expect['contains']!r}")
    if isinstance(expect.get('not_contains'), str) and expect['not_contains'] in output:
        failed.append(f"output contains {expect['not_contains']!r}")
    if expect.get('tests_pass') is True:
        tests_run, failures = parse_counts(output)
        if report.get('exit_code') != 0 or not execution_evidence(output, tests_run, failures):
            failed.append('tests did not pass')
    return not failed, failed
