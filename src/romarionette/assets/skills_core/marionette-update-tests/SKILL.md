---
name: marionette-update-tests
description: >-
  Update or add tests in strict Phase A (Red) mode without touching production
  source files
---

# Update Tests (Phase A — Red) Skill

## Trigger Scope

Invoke when requirements genuinely change or when adding regression tests before implementation work begins.

## Hard Constraints (Do / Don't)

- **Do** edit ONLY files under `tests/` (never touch production source files under `src/`).
- **Do** include at least one negative, fault-injection, or perturbed/randomized case alongside the happy path.
- **Do** bind tests with `@marionette_covers(...)` (and `@marionette_chaos` for fault injection) and include explicit `marionette_expect.*` / `marionette_sim.expect.*` assertions (`testing.require_expectations: error`).
- **Do** run pytest and confirm the new tests FAIL for the expected reason before stopping for human review.
- **Don't** weaken, delete, or skip existing assertions just to make CI green.
- **Don't** label a direct-import unit test as `tier=2` or `tier=3`.

## Reference Boilerplate

```python
from romarionette.pytest_plugin.markers import marionette_covers


@marionette_covers("control", "sensor_slip_recovery", tier="unit")
def test_recovery_rejects_slipped_odom_without_cheat_flag(marionette_expect) -> None:
    # Happy path: sensor disagreement alone triggers beacon fusion
    marionette_expect.equals("slip_detected", True, True)
    # Negative path: missing beacon measurement fails cleanly without cheat flags
    marionette_expect.that("fallback_active", True, expected="fallback", actual="fallback")
```

## Required Verification Command

```bash
uv run pytest tests/ -v
```
