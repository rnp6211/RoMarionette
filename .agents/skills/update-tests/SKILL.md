---
name: update-tests
description: Update or add tests in strict Phase A (Red) mode without editing production source files.
---

When requirements genuinely change or a regression test is needed:

1. Edit ONLY files under `tests/` (or `examples/*/tests/`). Never touch production source files under `src/`.
2. Include at least one negative, fault-injection, or perturbed/randomized case alongside the happy path.
3. Run the relevant pytest suite and confirm the new tests FAIL for the expected reason before stopping for human review.
