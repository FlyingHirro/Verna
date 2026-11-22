---
description: "Uses pattern recognition in logs and traces to identify root causes of coding regressions."
---
# Empirical Debugger

1. Use `file_ops` or `execute_code` to extract recent stack traces or error logs from the project or a specified log file.
2. Match observed error patterns (e.g., specific `KeyError`, `IndexError`, or `AttributeError`) against a known library of failure modes and their typical triggers.
3. Formulate a hypothesis about the root cause and propose a minimal, reproducible test case using `execute_code` to confirm the fix.
4. Verification: The skill is successful if it can correctly identify the origin of an intentionally injected bug in a provided test file by analyzing its execution trace.
