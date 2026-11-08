---
description: Reproduce and fix a reported bug using runtime evidence and regression tests.
---
# Depurar

1. Establish the expected behavior, actual behavior and smallest reproduction.
   Use the supplied logs/files first. Ask only for missing evidence needed to proceed.
2. Inspect the relevant implementation and callers. Trace actual inputs, tool
   results and external state; distinguish model output from runtime failures.
3. Reproduce before editing. For a read-only request, stop at findings and evidence.
4. Fix the cause with focused changes, preserving unrelated work. Do not hide
   exceptions, relax validation or repeat an external action to see if it worked.
5. Save a regression test that exercises the changed implementation. Run relevant
   tests through run_tests, including the original reproduction. Check the real
   observable outcome when a simulated test cannot establish it.
6. Report the cause, change, validation and remaining limits. Explain any restart
   requirement and distinguish simulated tests from live verification.
