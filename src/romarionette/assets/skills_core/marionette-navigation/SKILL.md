---
name: marionette-navigation
description: >-
  Use when working on SLAM, localization, TF trees, costmaps, or path planners
---

# Navigation & Localization Skill

## Trigger Scope

Activate when modifying SLAM, EKF/UKF localization, TF trees, costmaps, path planners, or navigation launch configurations.

## Hard Constraints (Do / Don't)

- **Do** verify `/clock` readiness and required TF transforms (`map -> odom -> base_link`) via sim-time probes (`marionette_sim._backend.tf_available(...)`) before dispatching goals.
- **Do** enforce finite poses (no `NaN`/`Inf`), bounded EKF covariance, and monotonic TF timestamps.
- **Do** isolate read-only TF/odom invariants (`readonly-parallel`) from goal or recovery tests (`mutating-fast` / `mutating-slow`).
- **Do** use `isolation_scope` + `step()` + `expect.truth_vs_estimated(...)` / `expect.pose(...)` in Tier 2 navigation tests.
- **Don't** poll TF or planner readiness with `time.sleep()`; use `marionette_sim.wait_until(..., sim_timeout_s=...)`.
- **Don't** mutate global world state inside `readonly-parallel` navigation checks.

## Reference Boilerplate

```python
from romarionette.core.sim.bridge import Pose
from romarionette.pytest_plugin.markers import marionette_covers


@marionette_covers("control", "approach_dock_zone", tier=2, priority="P1")
def test_navigation_tf_and_pose_hold(marionette_sim, marionette_topics) -> None:
    odom_topic = marionette_topics["odom"]
    marionette_sim.set_total_steps(1)
    with marionette_sim.isolation_scope({"rover_beta": Pose(0.0, 0.0, 0.15, 0.0)}):
        with marionette_sim.step("verify readiness and tf"):
            marionette_sim.wait_for_topic(odom_topic, timeout_s=5.0)
            marionette_sim.expect.that(
                "odom_to_base_tf",
                marionette_sim._backend.tf_available("odom", "base_link"),
                expected="TF odom -> base_link available",
                actual="check tf_available",
            )
```

For LiDAR sector occlusion and dynamic popup-obstacle tests, see **`marionette-testing-chaos`** (`LaserScanChaosMutator`, `popup_obstacle`).

## Required Verification Command

```bash
uv run romarionette audit && uv run pytest -v
```
