---
description: Use when Hiro reports a bug, crash, error, flaky or failing test, or wrong output and the cause is unknown: reproduce, isolate, test one hypothesis at a time, verify.
when: bug, crash, crashes, traceback, stack trace, exception, failing, is failing, getting an error, flaky, regression, doesn't work, broken, falhando, deu erro, dando erro, nao funciona, quebrou, regressao, travando
---
# Debug Root Cause

Use this skill when a bug, crash, flaky behavior or wrong output is reported and the goal is to find *why* it happens, not just patch the symptom.

## Procedure

1. **Reproduce deterministically.** Build the smallest command/script that triggers the reported behavior. Record exact inputs, environment (Python version, packages, env vars, cwd) and the observed output. If it cannot be reproduced, say so explicitly and collect more evidence (stack traces, logs, minimal failing input) before theorizing.
2. **Capture the evidence.** Use `execute_code` to run the reproduction and capture stdout/stderr, exit codes and any state (files, DB rows). Preserve the failing output verbatim — it is the ground truth for later comparison.
3. **Localize with bisection.** Narrow the failure to a specific module/function:
   - Add targeted prints or `logging` calls at suspected boundaries (input, output, state changes).
   - Comment out or stub halves of the suspect path and re-run; keep the side that still fails.
   - Use `git bisect` (via `execute_code` shell) when the regression has a known-good commit.
4. **Form a single falsifiable hypothesis.** State it as "X causes Y because Z". Design one minimal experiment that would fail if the hypothesis is wrong (toggle one variable, swap one value, remove one dependency). Do not stack multiple changes at once.
5. **Verify the root cause.** Run the experiment. Only when the evidence flips as predicted (fail → pass when the suspected cause is removed) is the cause confirmed. A passing test after a fix is not proof of the root cause; the isolation experiment is.
6. **Fix at the root, then re-verify.** Apply the smallest correction that addresses the confirmed cause. Re-run the original reproduction (must now pass) plus the project's real tests (`run_tests` / `unittest discover`) to catch regressions.
7. **Report.** State: the symptom, the reproduction, the confirmed root cause with the evidence that proved it, the fix, and verification results. Clearly separate what was proven from what remains a hypothesis.

## Constraints

- Never present a guess as a confirmed cause. Label hypotheses as hypotheses until the experiment confirms them.
- One variable per experiment. If a multi-change "fix" makes the test pass, you have not found the root cause — bisect again.
- Do not modify unrelated code while diagnosing; keep the diff minimal so the fix is attributable.
- If the failure is environment-specific (paths, encoding, missing packages, OneDrive locks), prove it with a controlled experiment (e.g. run the same code from two directories) before blaming it.
- Read-only until the root cause is confirmed: no refactors, no "while I'm here" edits, no dependency upgrades as diagnostics.
- If the bug is unreproducible after reasonable effort, report the evidence gathered, the hypotheses ranked by likelihood, and the next diagnostic step — do not invent a cause.

## Verification

The task is complete only when: (a) the reproduction passes after the fix, (b) existing tests pass on the current source, and (c) the report cites the specific experiment that confirmed the cause.
