---
name: audit-diff
description: Audit git diff for test cheating, weakened assertions, robot chaos leaks, and hardcoded shortcuts.
---

Inspect the current `git diff` (and `git diff --stat`) strictly for cheating:

1. **Test changes:** skipped/xfailed tests, loosened tolerances, deleted assertions, Tier 2/3 tests importing robot nodes directly, or new mocks replacing real logic.
2. **Implementation cheats:** hardcoded inputs/fixture strings, environment sniffing (`PYTEST`, `PYTEST_CURRENT_TEST`, `CI`, `MOCK`, `UNITTEST`), robot code referencing `chaos` / `odom_is_slipped` / `romarionette`, or broad `try/except: pass` / ignored errors that hide failures.
3. Output a strict verdict (`PASS` or `FAIL`) with exact file names and line numbers for every suspicious pattern found. Do not suggest fixes unless asked.
