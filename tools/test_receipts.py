"""Test receipts from any recognised test command, and harness-checked expectations.

A receipt states what a real test run proved: the runner, whether it passed (exit code 0,
at least one test when the count is known, no failures) and the project's file hashes
when it ran, so a later edit makes it stale. It replaces "verification" by throwaway
scripts and no longer requires the unittest-only run_tests tool.
"""
import re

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
    if identity in _RUNNERS:
        return identity
    program = identity.split()[0]
    if program in _BARE_RUNNERS:
        return program
    argv = args.get('argv') if isinstance(args.get('argv'), list) else str(args.get('command') or '').split()
    if program == 'node' and '--test' in argv:
        return 'node --test'
    if program in {'npm', 'pnpm', 'yarn'} and argv[1:3] == ['run', 'test']:
        return f'{program} run test'
    return None


def _int(value):
    return int(value) if value is not None else 0


def parse_counts(output):
    """(tests run, failures + errors) from common runner summaries, or (None, None)."""
    text = str(output or '')
    match = re.search(r'Ran (\d+) tests? in', text)  # unittest
    if match:
        failed = re.search(r'FAILED \(([^)]*)\)', text)
        bad = sum(int(n) for n in re.findall(r'(?:failures|errors)=(\d+)', failed.group(1))) if failed else 0
        return int(match.group(1)), bad
    match = re.search(r'Tests:\s+(?:(\d+) failed, )?(?:\d+ skipped, )?(?:(\d+) passed, )?(\d+) total', text)  # jest/vitest
    if match:
        return int(match.group(3)), _int(match.group(1))
    match = re.search(r'test result: \w+\. (\d+) passed; (\d+) failed', text)  # cargo
    if match:
        return int(match.group(1)) + int(match.group(2)), int(match.group(2))
    match = re.search(r'# tests (\d+).*?# fail (\d+)', text, re.S)  # node --test (TAP)
    if match:
        return int(match.group(1)), int(match.group(2))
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


def receipt(runner, project, report, before, after):
    """A receipt for one finished test command; passed only if nothing changed while it ran."""
    output = f"{report.get('stdout') or ''}\n{report.get('stderr') or ''}"
    tests_run, failures = parse_counts(output)
    passed = (report.get('exit_code') == 0 and not report.get('timed_out') and before == after
              and (tests_run is None or tests_run > 0) and not failures)
    return {'project': project, 'runner': runner, 'passed': bool(passed), 'tests_run': tests_run,
            'failures': failures, 'snapshot': after, 'universal': True}


def check_expect(expect, report):
    """(met, [unmet descriptions]) for an `expect` clause against a command report."""
    if not isinstance(expect, dict) or not expect:
        return True, []
    output = f"{report.get('stdout') or ''}\n{report.get('stderr') or ''}"
    failed = []
    if 'exit_code' in expect and report.get('exit_code') != expect['exit_code']:
        failed.append(f"exit code {report.get('exit_code')} (expected {expect['exit_code']})")
    if isinstance(expect.get('contains'), str) and expect['contains'] not in output:
        failed.append(f"output does not contain {expect['contains']!r}")
    if isinstance(expect.get('not_contains'), str) and expect['not_contains'] in output:
        failed.append(f"output contains {expect['not_contains']!r}")
    if expect.get('tests_pass') is True:
        tests_run, failures = parse_counts(output)
        if report.get('exit_code') != 0 or failures or tests_run == 0:
            failed.append('tests did not pass')
    return not failed, failed
