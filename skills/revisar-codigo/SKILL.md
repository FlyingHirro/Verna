---
description: Review implementation changes for concrete bugs, regressions and missing verification.
---
# Revisar código

Read the requested files and their relevant callers/tests. Establish the expected
behavior from the user's request and project conventions. Prioritize correctness,
data loss, authorization, cancellation, error paths and compatibility.

For each finding, identify a concrete trigger, the affected path and its effect.
Quote the relevant file/location and explain the smallest useful correction.
Distinguish reproduced failures from hypotheses. Avoid style-only findings unless
requested. If no material bug is found, say so and identify verification gaps.

A review request is read-only unless the user also requests fixes. Do not edit,
install packages, start services or execute mutating reproductions during a
read-only review. When fixes are requested, implement scoped corrections and run
tests of the actual implementation before reporting completion.
