---
name: marionette-update-tests
description: Update or add tests in strict Phase A (Red) mode without touching production source files
---

# Update Tests (Phase A — Red) Skill

## Trigger Scope

Invoke when requirements genuinely change or when adding regression tests before implementation work begins.

## Hard Constraints (Do / Don't)

- **Do** edit ONLY files under `tests/` (never touch production source files under `src/`).
- **Do** include at least one negative, fault-injection, or perturbed/randomized case alongside the happy path.
- **Do** run pytest and confirm the new tests FAIL for the expected reason before stopping for human review.
- **Don't** weaken, delete, or skip existing assertions just to make CI green.
- **Don't** label a direct-import unit test as `tier=2` or `tier=3`.

## Reference Boilerplate

```python
from romarionette.pytest_plugin.markers import marionette_covers


@marionette_covers("control", "sensor_slip_recovery", tier="unit")
def test_recovery_rejects_slipped_odom_without_cheat_flag() -> None:
    # Happy path: sensor disagreement alone triggers beacon fusion
    assert compute_dock_recovery_vx(0.75, beacon_rel_x=1.00) == 0.0
    # Negative / fault-injection path: beacon blackout falls back cleanly
    assert compute_dock_recovery_vx(0.50, beacon_rel_x=None) > 0.0
```

## Required Verification Command

```bash
uv run pytest tests/ -v
```
