---
name: marionette-navigation
description: >-
  Use when working on SLAM, localization, TF trees, costmaps, or path planners
---

# Navigation & Localization Skill

## Trigger Scope

Activate when modifying SLAM, EKF/UKF localization, TF trees, costmaps, path planners, or navigation launch configurations.

## Hard Constraints (Do / Don't)

- **Do** verify `/clock` readiness and required TF transforms (`map -> odom -> base_link`) via sim-time probes before dispatching goals.
- **Do** enforce finite poses (no `NaN`/`Inf`), bounded EKF covariance, and monotonic TF timestamps.
- **Do** isolate read-only TF/odom invariants (`readonly-parallel`) from goal or recovery tests (`mutating-fast` / `mutating-slow`).
- **Don't** poll TF or planner readiness with `time.sleep()`; use `marionette_sim.wait_until(..., sim_timeout_s=...)`.
- **Don't** mutate global world state inside `readonly-parallel` navigation checks.

## Reference Boilerplate

```python
from romarionette.core import Pose
from romarionette.pytest_plugin.markers import marionette_covers


@marionette_covers(subsystem="navigation", contract="nav.goal_reach", tier=2, priority="P1")
def test_navigation_checkpoint_recovery(marionette_sim, marionette_assert) -> None:
    assert marionette_sim.teleport("rover", Pose(x=2.0, y=-1.0, yaw=0.0))
    marionette_sim.wait_until(lambda: marionette_sim.sim_time() >= 0.5, sim_timeout_s=10.0)
    snap = marionette_sim.capture_forensics(["rover"])
    assert marionette_assert.pose_within(snap["poses"]["rover"], Pose(2.0, -1.0), tol_m=0.1)
```

## Required Verification Command

```bash
uv run pytest -q tests/
```
