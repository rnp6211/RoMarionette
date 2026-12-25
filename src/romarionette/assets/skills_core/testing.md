# Deterministic Testing Skill

## Trigger Scope

Activate when writing, organizing, or debugging unit, simulation, or HIL tests under Marionette's wave scheduler and `@marionette.covers` contract matrix.

## Hard Constraints (Do / Don't)

- **Do** write a failing test first before implementing new behavior or bug fixes.
- **Do** bind every test to its contract with `@marionette.covers("<contract_id>")` and choose the right wave (`readonly-parallel`, `mutating-fast`, `mutating-slow`).
- **Do** mock subprocess and ROS/Gazebo calls in `RoMarionette`'s own tests so the suite runs in seconds without Gazebo.
- **Don't** use `time.sleep()` in tests or harnesses; synchronize exclusively via `/clock` sim-time.
- **Don't** use `priority` to skip or filter tests (`priority` orders within a wave only); never weaken or skip assertions to pass CI.

## Reference Boilerplate

```python
from pathlib import Path
from unittest.mock import MagicMock


def test_contract_execution_mocked(tmp_path: Path) -> None:
    runner = MagicMock(return_value=0)
    assert runner(tmp_path) == 0
```

## Required Verification Command

```bash
uv run pytest -q
```
