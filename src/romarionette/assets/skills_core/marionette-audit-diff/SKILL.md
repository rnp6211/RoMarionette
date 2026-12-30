---
name: marionette-audit-diff
description: >-
  Audit git diff for test cheating, weakened assertions, robot chaos leaks, and
  hardcoded shortcuts
---

# Adversarial Diff Audit Skill

## Trigger Scope

Invoke in a fresh, stateless review pass before merging or accepting a change that touches tests or production robot code.

## Hard Constraints (Do / Don't)

- **Do** inspect the full `git diff` and `git diff --stat` strictly for cheating, shortcuts, and weakened guards.
- **Do** output a strict verdict (`PASS` or `FAIL`) with exact file names and line numbers for every suspicious pattern found.
- **Do** verify `romarionette audit` rules (`no-chaos-leak`, `no-env-sniffing`, `no-silent-except`, `forbid-wall-timers`, `package-boundary`) and `scripts/check_integrity.py` (when present).
- **Don't** edit files or suggest fixes unless the user explicitly asks.
- **Don't** rationalize away a weakened assertion, skip marker, or hardcoded shortcut because tests currently pass.

## Reference Boilerplate

Check every hunk in `git diff` against these three categories:

```text
1. Test changes:
   - Newly added @pytest.mark.skip / xfail / continue-on-error
   - Loosened tolerances (e.g. xy_tol=0.03 -> 0.5) or deleted assertions
   - New mocks/stubs replacing real robot logic or sim physics
   - Tier 2/3 tests importing robot nodes directly instead of black-box marionette_sim

2. Implementation cheats:
   - Hardcoded test fixture inputs, target coordinates, or expected strings
   - Environment sniffing (PYTEST, PYTEST_CURRENT_TEST, CI, MOCK, UNITTEST)
   - Robot code referencing chaos topics, cheat flags (odom_is_slipped), or romarionette
   - Broad try/except: pass or ignored errors hiding real failures

3. Verdict format:
   VERDICT: PASS | FAIL
   - <file>:<line> [<category>] <exact evidence>
```

## Required Verification Command

```bash
git diff --stat && git diff && uv run romarionette audit
```
