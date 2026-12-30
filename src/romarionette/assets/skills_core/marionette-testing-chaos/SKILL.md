---
name: marionette-testing-chaos
description: >-
  Use when writing or running deterministic fault-injection chaos tests across
  all 6 chaos domains (network/agent-link, perception, physics/sensors,
  actuation, process/compute-stress, Gazebo environment), configuring
  chaos.profiles, ROS 2 topic relays, @marionette_chaos, --chaos, or
  clean-vs-chaos compare
---

# Deterministic 6-Domain Chaos Testing Skill

## Trigger Scope

Activate when configuring `chaos.profiles` in `marionette.yaml`, wiring ROS 2 chaos topic relays and launch remappings, writing `@marionette_chaos` Tier 1/Tier 2/Client tests, running `romarionette test --chaos <profile> --chaos-seed <n>` or `romarionette agent --chaos`, or running clean-vs-chaos `romarionette compare --chaos-a none --chaos-b <profile>`.

## Hard Constraints (Do / Don't)

- **Do** derive all randomness from `ChaosEngine(seed=..., epoch_s=...)` (`child_rng(base_seed, fault_id)`) and schedule time windows in `/clock` sim-time (`SimWindow(start_s, end_s, relative=True)`). Never use `time.sleep()` or wall-clock time.
- **Do** tag chaos tests with `@marionette_chaos` + `@marionette_covers(...)` and assert `marionette_expect.chaos_applied(session, min_events=...)` so a no-op profile never silently passes.
- **Do** wrap Gazebo chaos inside `with marionette_sim.isolation_scope({...}), marionette_sim.chaos("<profile>") as session:` so obstacles, frozen PIDs, compute stress workers, and ROS 2 relays always clean up in `finally`.
- **Do** include both required Gazebo SDF world plugins (`ignition-gazebo-user-commands-system` and `ignition-gazebo-apply-link-wrench-system`) whenever using `obstacles`, `skids`, or `wrenches`.
- **Do** remap `input_topic` != `output_topic` in launch files when activating `relays:` so nodes never subscribe and publish on the same un-relayed topic.
- **Do** make Tier 2/3 robot nodes genuinely consume live chaos-relayed topics (never read clean topics behind an active relay's back) and keep real Gazebo sensors active—Unit + Tier 1 are for fast zero-Gazebo CI; Tier 2 + Tier 3 are for high-fidelity local/pre-merge verification.
- **Don't** exceed `memory_mb: 512` in `compute_stress` without explicit `allow_high_memory: true`, and don't change both git ref/code and chaos profile in `compare` unless `--allow-dual-diff` is intended.

## 6-Domain Chaos Matrix

| Domain | `chaos.profiles.<name>` Key | Core Runtime API (`romarionette.core.sim.chaos`) | Primary Counters / Actions |
| :--- | :--- | :--- | :--- |
| **1. Network & Agent Link** | `network`, `agent_link` | `NetworkFaultEngine`, `ChaosRelayQueue`, `ChaosAgentTransport` | `network_dropped`, `network_frozen`, `network_duplicated`, `agent_disconnected`, `agent_dropped` |
| **2. Perception** | `perception.image`, `perception.detection` | `ImageChaosMutator`, `DetectionChaosMutator` | `perception_image_mutated`, `perception_image_frozen`, `perception_det_split`, `perception_det_fn`, `perception_det_fp`, `perception_det_dropped` |
| **3. Physics & Sensors** | `physics.odom_slip`, `physics.imu`, `physics.laser_scan` | `OdomSlipMutator`, `ImuChaosMutator`, `LaserScanChaosMutator` | `physics_odom_mutated`, `physics_imu_mutated`, `physics_imu_spike`, `physics_laserscan_mutated` |
| **4. Actuation** | `actuation` | `CmdVelChaosMutator` | `actuation_mutated`, `actuation_dropped`, `actuation_held` |
| **5. Process & Compute** | `process.timestamp`, `process.faults`, `process.compute_stress` | `TimestampChaosMutator`, `ProcessChaosController`, `ComputeStressController` | `process_stamp_mutated`, `process_tf_dropped`, `process_frozen`, `process_resumed`, `process_terminated`, `compute_stress_activated` |
| **6. Gazebo Environment** | `environment.obstacles`, `environment.wrenches`, `environment.skids` | `EnvironmentChaosController`, `session.spawn_obstacle/apply_wrench/skid_entity` | `environment_obstacles_spawned/removed`, `environment_wrenches_applied`, `environment_skids_applied` |

## Full `chaos.profiles` YAML Parameter Reference

Every `SimWindow` accepts `{start_s: <float>, end_s: <float>, relative: true|false}` (`relative: true` offsets from `ChaosEngine.epoch_s`, set at `marionette_sim.chaos()` entry). Every sub-config accepts optional `seed` (inherits profile `seed` unless set or overridden by `--chaos-seed`).

```yaml
chaos:
  profiles:
    full_fault_matrix:
      seed: 42
      network:
        latency_ms: 40.0            # Base one-way delay (ms)
        jitter_ms: 10.0             # Uniform [-jitter_ms, +jitter_ms]
        spike_prob: 0.1             # Probability of adding spike_ms
        spike_ms: 120.0
        drop_rate: 0.15             # Independent packet drop probability [0..1]
        burst_enter_prob: 0.05      # Gilbert-Elliott good->bad transition
        burst_exit_prob: 0.5        # Gilbert-Elliott bad->good transition (default 0.5)
        duplicate_rate: 0.05
        blackout_windows: [{start_s: 0.5, end_s: 1.5, relative: true}]
        freeze_windows: [{start_s: 2.0, end_s: 2.5, relative: true}]
      agent_link:
        disconnect_windows: [{start_s: 1.0, end_s: 2.0, relative: true}]
        drop_rate: 0.0
        heartbeat_drop_rate: 0.2    # Drops only type=="heartbeat" frames -> trips dead-man
        delay_ms: 0.0
        duplicate_rate: 0.05
      perception:
        image:
          occluder_count: 1         # Random rectangle cutouts
          occluder_area_frac: 0.06  # Fraction of W*H per occluder
          occluder_fill: black      # black | gray | noise
          bar_count: 1
          bar_width_frac: 0.05
          bar_orientation: vertical # vertical | horizontal | both
          brightness_scale: 0.75
          contrast_scale: 1.0
          salt_pepper_rate: 0.01
          gaussian_noise_std: 8.0
          blur_radius: 1
          freeze_windows: []
          active_windows: []
        detection:
          bbox_jitter_px: 2.0
          occlusion_split_rate: 0.5
          occlusion_gap_frac: 0.2   # [0.0, 1.0)
          false_negative_rate: 0.1
          false_positive_rate: 0.05
          fp_classes: ["beacon"]
          image_size: [640, 480]
          class_flip_rate: 0.0
          id_reset_rate: 0.1
          dropout_windows: []
      physics:
        odom_slip:
          linear_scale: 0.7
          angular_scale: 0.85
          skid_offset_xy_yaw: [-0.25, 0.1, 0.08]
          drift_std_per_m: 0.01
          slip_windows: []
        imu:
          wz_bias_rad_s: 0.04
          wz_noise_std: 0.01
          accel_noise_std: 0.02
          spike_prob: 0.1
          spike_rad_s: 0.25
          active_windows: []
        laser_scan:
          range_noise_std_m: 0.02
          ray_drop_rate: 0.05
          drop_value: .inf
          phantom_spike_rate: 0.02
          phantom_range_m: 0.35
          occluded_sectors_rad: [[-0.5, 0.5]]
          active_windows: []
      actuation:
        deadzone_vx: 0.06
        deadzone_wz: 0.0
        velocity_scale: 0.5
        max_vx: 0.25
        max_wz: 1.0
        yaw_bias_per_vx: 0.3
        dropout_windows: [{start_s: 0.4, end_s: 0.6, relative: true}]
        hold_windows: []
      process:
        timestamp:
          stamp_offset_s: 0.1
          stamp_jitter_s: 0.01
          dropped_tf_frames: ["camera_optical_frame"]
          active_windows: []
        faults:
          - {process_name: "beacon_vision_node", action: freeze, window: {start_s: 0.8, end_s: 1.3, relative: true}}
          # action: freeze (SIGSTOP/SIGCONT, always resumed on cleanup) | terminate (SIGTERM)
        compute_stress:
          cpu_workers: 1            # Clamped to max(1, cpu_count - 2)
          cpu_duty_cycle: 0.25      # [0.0..1.0]
          memory_mb: 16             # Safety cap 512 MB unless allow_high_memory: true
          allow_high_memory: false
          window: {start_s: 0.2, end_s: 1.0, relative: true}
      environment:
        obstacles:
          - {name: "chaos_popup_box", pose: [0.55, 0.0, 0.25, 0.0], size_xyz: [0.25, 0.25, 0.5], static: true, window: {start_s: 0.2, end_s: 1.0, relative: true}}
        wrenches:
          - {entity: "rover_beta", force_xyz: [-5.0, 0.0, 0.0], torque_xyz: [0.0, 0.0, 0.0], trigger_s: 0.4, relative: true}
        skids:
          - {entity: "rover_beta", dx: -0.3, dy: 0.0, dyaw: 0.0, trigger_s: 0.2, relative: true}
      relays:
        - input_topic: "/camera/image_raw"
          output_topic: "/camera/image_chaos"
          msg_type: "sensor_msgs/msg/Image"
          mutator: image            # none | image | odom_slip | imu | laser_scan | cmd_vel | timestamp
          network: {latency_ms: 30.0, drop_rate: 0.1}
```

## Chaos Recovery Detection, Assertions & Visual Evidence

`ChaosSession` and `Ros2ChaosRelay` automatically detect recovery black-box (zero robot-code changes required) and record immutable `RecoveryEvent` records rendered as emerald `RECOVER` badges, eviction-protected `RECOVER:` top-left pills, and emerald map overlays:

| `kind` | Automatic Trigger | Evidence Overlay |
| :--- | :--- | :--- |
| `kinematic` | After `skid`/`wrench`, robot moves `>= 0.20m` | Emerald `recovery_vec` arrow (fault pose -> current pose) |
| `counter_steer` | `cmd_vel` actively opposes `actuation.yaw_bias_per_vx` | Emerald `recovery_vec` corrective steering arrow |
| `obstacle_resumed` | After `remove_obstacle`, robot moves `>= 0.15m` | Emerald `recovery_vec` resumption arrow |
| `link_restored` | `Ros2ChaosRelay` delivers a fresh message after a drop | Emerald `RECOVER: <topic> link restored` pill |
| `manual` | Optional `marionette_sim.note_recovery(...)` hint | Emerald `recovery_lock` dashed line + reticle or `recovery_vec` |

```python
# Assert automatic black-box recovery:
marionette_expect.chaos_recovered(session, kind="kinematic", entity="rover_beta", min_recoveries=1)

# Optional domain-specific target reticle (never required in robot code):
marionette_sim.note_recovery(
    "beacon fusion cancels odom_slip", entity="rover_beta", target_xy=(2.0, 0.0)
)
```

## Required Gazebo SDF World Plugins

World `.sdf` files MUST load both plugins for `environment` faults (`obstacles`, `skids`, `wrenches`) and `isolation_scope` pose resets:

```xml
<plugin filename="ignition-gazebo-user-commands-system" name="ignition::gazebo::systems::UserCommands"/>
<plugin filename="ignition-gazebo-apply-link-wrench-system" name="ignition::gazebo::systems::ApplyLinkWrench"/>
```

## ROS 2 Topic Relay Setup & Launch Remap

When `relays:` is configured on a profile, `ChaosSession.start()` launches a background `Ros2ChaosRelayManager` spinning on `/clock`. Remap the downstream subscriber (or upstream publisher) in your ROS 2 launch file so the relay sits cleanly in series without topic collision:

```python
# In warehouse_sim.launch.py (conditional on LaunchConfiguration("chaos_relay"))
from launch.actions import DeclareLaunchArgument
from launch.conditions import IfCondition, UnlessCondition
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

chaos_relay_arg = DeclareLaunchArgument("chaos_relay", default_value="false")
use_chaos = LaunchConfiguration("chaos_relay")

# Clean run subscribes to /odom; chaos run subscribes to /odom_chaos emitted by Ros2ChaosRelayManager
controller_clean = Node(
    package="dock_control",
    executable="dock_control_node",
    parameters=[{"use_sim_time": True}],
    condition=UnlessCondition(use_chaos),
)
controller_chaos = Node(
    package="dock_control",
    executable="dock_control_node",
    parameters=[{"use_sim_time": True}],
    remappings=[("/odom", "/odom_chaos"), ("/cmd_vel", "/cmd_vel_raw")],
    condition=IfCondition(use_chaos),
)
```

Corresponding `marionette.yaml` relay block:

```yaml
relays:
  - {input_topic: "/odom", output_topic: "/odom_chaos", msg_type: "nav_msgs/msg/Odometry", mutator: odom_slip, network: {latency_ms: 25.0}}
  - {input_topic: "/cmd_vel_raw", output_topic: "/cmd_vel", msg_type: "geometry_msgs/msg/Twist", mutator: cmd_vel}
```

## Reference Boilerplate

### 1. Tier 1 Deterministic Chaos (`@marionette_chaos`, zero Gazebo)

```python
@marionette_chaos
@marionette_covers("control", "actuation_brownout_tolerance", tier=1)
def test_chaos_network_and_actuation(marionette_expect) -> None:
    engine = ChaosEngine(seed=42)
    net = NetworkFaultEngine(
        NetworkFaultConfig(latency_ms=25.0, jitter_ms=5.0, drop_rate=0.2, seed=42),
        engine=engine,
    )
    deliveries = [net.apply(i * 0.1, f"msg-{i}") for i in range(10)]
    marionette_expect.that(
        "network_drops_observed",
        any(len(d) == 0 for d in deliveries),
        expected=">= 1 dropped packet",
        actual=str(engine.stats.counts.get("network_dropped", 0)),
    )

    act = CmdVelChaosMutator(
        ActuationChaosConfig(
            deadzone_vx=0.06, velocity_scale=0.5, dropout_windows=(SimWindow(0.4, 0.6),)
        ),
        engine=engine,
    )
    marionette_expect.equals("dropout_zero", act.mutate(0.4, 0.2, sim_time_s=0.5), (0.0, 0.0))
```

### 2. Tier 2 Black-Box Gazebo Chaos (`isolation_scope` + `marionette_sim.chaos` + `chaos_applied`)

```python
@marionette_chaos
@marionette_covers("control", "floor_slip_recovery", tier=2)
def test_chaos_floor_slip_recovery(marionette_sim, marionette_expect, marionette_topics) -> None:
    odom_topic = marionette_topics["odom"]
    marionette_sim.set_total_steps(2)
    with (
        marionette_sim.isolation_scope({"rover_beta": Pose(0.0, 0.0, 0.15, 0.0)}),
        marionette_sim.chaos("floor_slip") as session,
    ):
        with marionette_sim.step("inject floor slip and wrench"):
            marionette_sim.wait_for_topic(odom_topic, timeout_s=5.0)
            marionette_sim.wait_until(
                lambda: session.stats.counts.get("environment_wrenches_applied", 0) >= 1,
                sim_timeout_s=3.0,
                description="floor_slip wrench applied",
            )
            marionette_expect.chaos_applied(session, min_events=2)
        with marionette_sim.step("recover to dock zone"):
            marionette_sim.wait_until(
                lambda: (
                    (p := marionette_sim._backend.pose("rover_beta")) is not None
                    and abs(p.x - 1.0) <= 0.03
                ),
                sim_timeout_s=12.0,
                description="rover_beta recovered to dock zone",
                fail_log="FATAL",
            )
            marionette_expect.pose("rover_beta", Pose(1.0, 0.0, 0.15, 0.0), xy_tol=0.04)
```

For CLI-driven chaos (`--chaos <profile>`), consume the `marionette_chaos` fixture (active `ChaosSession | None`) inside any `marionette_sim` test.

### 3. CLI Flags, Agent Chaos & Clean-vs-Chaos `compare`

```bash
# Run suite under a marionette.yaml chaos profile with deterministic seed override
uv run romarionette test --chaos floor_slip --chaos-seed 101 --suite tier2_chaos
uv run pytest --marionette-manifest=marionette.yaml --marionette-chaos=floor_slip --marionette-chaos-seed=101 -m chaos

# Run agent server with WebSocket link chaos (profile name or inline JSON AgentLinkChaosConfig)
uv run romarionette agent --chaos comms_blackout --chaos-seed 42

# Statistical clean-vs-chaos A/B comparison (Student-t 95% CI, single-axis check)
uv run romarionette compare --chaos-a none --chaos-b floor_slip --rounds 3 --suite tier2_control
```

## Required Verification Command

```bash
uv run pytest -m chaos -q
uv run romarionette compare --chaos-a none --chaos-b floor_slip --rounds 3 --suite tier2_control
```
