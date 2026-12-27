---
name: marionette-testing
description: >-
  Use when writing, organizing, or debugging Marionette unit, simulation, or HIL
  tests: wave scheduling, @covers contract coverage, tiers, and /clock sim-time waits
---

# Deterministic Testing Skill

## Trigger Scope

Activate when writing, organizing, or debugging unit, simulation, or HIL tests under Marionette's wave scheduler and `@covers(subsystem=..., contract=..., tier=..., priority=...)` contract matrix.

## Hard Constraints (Do / Don't)

- **Do** write a failing test first before implementing new behavior or bug fixes.
- **Do** bind every test with `@covers(subsystem=..., contract=..., tier=..., priority=...)` (e.g. `priority="P1"` or `10`; orders within a wave only, never filters).
- **Do** mock subprocess and ROS/Gazebo calls in `RoMarionette`'s own tests so the suite runs without Gazebo.
- **Don't** use `time.sleep()` in tests or harnesses; synchronize exclusively via `/clock` sim-time (`marionette_sim.wait_sim` / `wait_until`).
- **Don't** cheat test tiers: never import robot controllers/nodes or manually `.step()` them inside a `tier=2` or `tier=3` test body, and never use `marionette_sim` as a decorative prop. Direct class/function calls belong in `tier="unit"`. Always disclose explicitly when an offline/mock backend is used instead of live ROS 2/Gazebo.

## Reference Boilerplate

### Tier 1 (bag/mock, zero Gazebo)

```python
from romarionette.core import Pose
from romarionette.pytest_plugin.markers import covers


@covers(subsystem="localization", contract="loc.odom", tier=1, priority="P0")
def test_odom_bag(marionette_bag, marionette_assert):
    assert marionette_bag.sim_duration_s() >= 0.0
    assert marionette_assert.pose_within(Pose(1.0, 2.0), Pose(1.01, 2.0), tol_m=0.03)
```

### Tier 2 (warm headless Gazebo checkpoint teleport)

```python
from romarionette.core import Pose
from romarionette.pytest_plugin.markers import covers


@covers(subsystem="navigation", contract="nav.recover", tier=2, priority="P1")
def test_recover_checkpoint(marionette_sim, marionette_assert):
    assert marionette_sim.teleport("rover", Pose(x=5.0, y=-2.0, yaw=1.57))
    marionette_sim.wait_until(lambda: marionette_sim.sim_time() >= 0.2, sim_timeout_s=5.0)
    snap = marionette_sim.capture_forensics(["rover"])
    assert marionette_assert.pose_within(snap["poses"]["rover"], Pose(5.0, -2.0))
```

### Tier 3 (full-stack `ScenarioSequence` + budgets)

```python
from romarionette.core import PerformanceBudgetsConfig
from romarionette.core.profiler import TelemetrySample, evaluate_budgets
from romarionette.pytest_plugin.markers import covers


@covers(subsystem="system", contract="sys.mission", tier=3, priority="P2")
def test_mission_budgets(marionette_sim):
    timings = (
        marionette_sim.sequence()
        .stage("nav")
        .step("drive", lambda: marionette_sim.wait_sim(1.0))
        .run(marionette_sim.sim_time)
    )
    marionette_sim.record_metric("nav_sim_s", float(timings[0]["sim_time_s"]))
    breaches = evaluate_budgets(
        [TelemetrySample(sim_time=1.0, wall_time=1.0, stage="nav", rtf=0.95)],
        PerformanceBudgetsConfig(min_rtf=0.8),
    )
    assert breaches == []
```

## Required Verification Command

```bash
uv run pytest -q
```
