---
name: marionette-movement
description: >-
  Use when modifying chassis kinematics, drivetrain drivers, cmd_vel bounds, or
  wheel odometry
---

# Movement & Locomotion Skill

## Trigger Scope

Activate when modifying chassis kinematics, wheel/joint odometry, `cmd_vel` subscribers, drivetrain drivers, or Gazebo motion plugins.

## Hard Constraints (Do / Don't)

- **Do** clamp linear (`vx`, `vy`) and angular (`wz`) velocity commands to robot kinematic limits before dispatching actuators.
- **Do** stamp wheel odometry with monotonic `/clock` sim-time (`header.stamp`) and finite pose/twist covariances.
- **Do** zero velocity commands immediately on dead-man lease expiry or `E_STOP` state transitions.
- **Do** wrap Tier 2 motion checks in `isolation_scope` + `step()` and assert `expect.pose(...)`, `expect.moving(...)`, or `expect.no_drift(...)`.
- **Don't** use `time.sleep()` to ramp velocities or wait for motion completion; synchronize via `/clock` sim-time.
- **Don't** import `romarionette` inside robot drivetrain or kinematics nodes.

## Reference Boilerplate

```python
from romarionette.core.sim.bridge import Pose
from romarionette.pytest_plugin.markers import marionette_covers


@marionette_covers("control", "hold_no_drift", tier=2, priority="P1")
def test_straight_drive_and_hold(marionette_sim, marionette_topics) -> None:
    odom_topic = marionette_topics["odom"]
    marionette_sim.set_total_steps(1)
    with marionette_sim.isolation_scope({"rover_beta": Pose(0.0, 0.0, 0.15, 0.0)}):
        with marionette_sim.step("verify odom and hold"):
            marionette_sim.wait_for_topic(odom_topic, timeout_s=5.0)
            marionette_sim.zero_cmd_vel()
            with marionette_sim.expect.soft():
                marionette_sim.expect.no_drift("rover_beta", duration_s=1.0, max_drift_m=0.02)
                marionette_sim.expect.topic_hz(odom_topic, min_hz=10.0)
```

For wheel-slip and actuation brownout fault injection, see **`marionette-testing-chaos`** (`OdomSlipMutator`, `CmdVelChaosMutator`).

## Required Verification Command

```bash
uv run romarionette audit && uv run pytest -v
```
