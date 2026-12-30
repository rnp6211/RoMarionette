---
name: marionette-control
description: >-
  Use when modifying closed-loop controllers, actuator state machines, or safety
  watchdogs
---

# Control Loops & Safety Skill

## Trigger Scope

Activate when modifying PID/MPC controllers, actuator state machines, safety watchdogs, or `marionette.yaml` control subsystem contracts.

## Hard Constraints (Do / Don't)

- **Do** compute control `dt` from `/clock` sim-time deltas (guarding `dt <= 0`) and clamp integrator windup and output saturation.
- **Do** transition actuators to a safe neutral/brake state on stale sensor watchdogs or fault injection.
- **Do** verify closed-loop response and overshoot using deterministic `ScenarioSequence` stage metrics.
- **Don't** use wall-clock sleep or wall timers inside control loops (`forbid_wall_timers: true`).
- **Don't** bypass safety interlocks or hardcode hardware device paths outside `marionette.yaml`.

## Reference Boilerplate

```python
from romarionette.core import Pose
from romarionette.pytest_plugin.markers import marionette_covers


@marionette_covers(subsystem="control", contract="ctrl.step_response", tier=2, priority="P0")
def test_controller_settles_within_envelope(marionette_sim, marionette_assert) -> None:
    assert marionette_sim.teleport("rover", Pose(x=0.0, y=0.0, yaw=0.0))
    marionette_sim.wait_until(lambda: marionette_sim.sim_time() >= 0.5, sim_timeout_s=5.0)
    snap = marionette_sim.capture_forensics(["rover"])
    assert marionette_assert.pose_within(snap["poses"]["rover"], Pose(0.0, 0.0), tol_m=0.05)
```

## Required Verification Command

```bash
uv run pytest -q tests/
```
