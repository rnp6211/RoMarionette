---
name: marionette-movement
description: >-
  Use when modifying chassis kinematics, drivetrain drivers, cmd_vel bounds, or wheel
  odometry
---

# Movement & Locomotion Skill

## Trigger Scope

Activate when modifying chassis kinematics, wheel/joint odometry, `cmd_vel` subscribers, drivetrain drivers, or Gazebo motion plugins.

## Hard Constraints (Do / Don't)

- **Do** clamp linear (`vx`, `vy`) and angular (`wz`) velocity commands to robot kinematic limits before dispatching actuators.
- **Do** stamp wheel odometry with monotonic `/clock` sim-time (`header.stamp`) and finite pose/twist covariances.
- **Do** zero velocity commands immediately on dead-man lease expiry or `E_STOP` state transitions.
- **Don't** use `time.sleep()` to ramp velocities or wait for motion completion; synchronize via `/clock` sim-time.
- **Don't** import `romarionette` inside robot drivetrain or kinematics nodes.

## Reference Boilerplate

```python
from romarionette.core import Pose
from romarionette.pytest_plugin.markers import marionette_covers


@marionette_covers(subsystem="movement", contract="move.cmd_vel_bounds", tier=2, priority="P1")
def test_straight_drive_displacement(marionette_sim, marionette_assert) -> None:
    assert marionette_sim.teleport("rover", Pose(x=0.0, y=0.0, yaw=0.0))
    marionette_sim.wait_until(lambda: marionette_sim.sim_time() >= 1.0, sim_timeout_s=5.0)
    snap = marionette_sim.capture_forensics(["rover"])
    assert marionette_assert.pose_within(snap["poses"]["rover"], Pose(0.0, 0.0), tol_m=0.1)
```

## Required Verification Command

```bash
uv run pytest -q tests/
```
