---
name: marionette-control
description: >-
  Use when modifying closed-loop controllers, actuator state machines, safety
  watchdogs, or control subsystem contracts
---

# Control Loops & Safety Skill

## Trigger Scope

Activate when modifying PID/MPC controllers, actuator state machines, safety watchdogs, or `marionette.yaml` control subsystem contracts.

## Hard Constraints (Do / Don't)

- **Do** compute control `dt` from `/clock` sim-time deltas (guarding `dt <= 0`) and clamp integrator windup and output saturation.
- **Do** transition actuators to a safe neutral/brake state on stale sensor watchdogs, `E_STOP`, or dead-man expiry.
- **Do** write Tier 2 control tests as 100% black-box via `marionette_sim` with `isolation_scope`, `step()`, `expect.*`, and `wait_until(..., fail_log="FATAL")`.
- **Do** test closed-loop recovery under fault injection (`floor_slip`, `motor_brownout`, `CmdVelChaosMutator` — see **`marionette-testing-chaos`**).
- **Don't** use wall-clock sleep or `create_wall_timer()` inside control loops (`forbid_wall_timers: true`).
- **Don't** import robot controller classes directly or call manual `.step()` loops inside `tier=2` or `tier=3` tests.

## Reference Boilerplate

```python
from romarionette.core.sim.bridge import Pose
from romarionette.pytest_plugin.markers import marionette_covers


@marionette_covers("control", "approach_dock_zone", tier=2, priority="P0")
def test_controller_settles_within_envelope(marionette_sim, marionette_topics) -> None:
    odom_topic = marionette_topics["odom"]
    marionette_sim.set_total_steps(2)
    with marionette_sim.isolation_scope({"rover_beta": Pose(0.0, 0.0, 0.15, 0.0)}):
        with marionette_sim.step("approach dock zone"):
            marionette_sim.wait_for_topic(odom_topic, timeout_s=5.0)
            marionette_sim.wait_until(
                lambda: (
                    (p := marionette_sim._backend.pose("rover_beta")) is not None
                    and abs(p.x - 1.0) <= 0.03
                ),
                sim_timeout_s=10.0,
                description="rover_beta reaching dock zone",
                fail_log="FATAL",
            )
            marionette_sim.expect.pose("rover_beta", Pose(1.0, 0.0, 0.15, 0.0), xy_tol=0.03)
        with marionette_sim.step("hold no drift"):
            with marionette_sim.expect.soft():
                marionette_sim.expect.no_drift("rover_beta", duration_s=1.0, max_drift_m=0.02)
                marionette_sim.expect.topic_hz(odom_topic, min_hz=10.0)
```

## Required Verification Command

```bash
uv run romarionette audit && uv run pytest -v
```
