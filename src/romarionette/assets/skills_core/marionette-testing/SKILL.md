---
name: marionette-testing
description: >-
  Use when writing, organizing, or debugging Marionette unit, Tier 1, Tier 1
  perception, Tier 2, Tier 3, or HIL tests: isolated scopes, step evidence,
  expectations, invariants, @marionette_covers contracts, and /clock sim-time waits
---

# Deterministic Testing Skill

## Trigger Scope

Activate when writing, organizing, or debugging any Marionette test under the wave scheduler and `@marionette_covers(subsystem=..., contract=..., tier=..., priority=...)`: pure-Python/C++ unit tests, bag/mock Tier 1 tests, perception Tier 1 tests, warm-Gazebo Tier 2 tests, full-stack Tier 3 missions, or Hardware-in-the-Loop (HIL) bench replays. For fault-injection, `chaos.profiles`, `@marionette_chaos`, `--chaos`, and clean-vs-chaos `compare`, see the dedicated **`marionette-testing-chaos`** skill.

## Hard Constraints (Do / Don't)

- **Do** write a failing test first before implementing new behavior or bug fixes.
- **Do** bind every test with `@marionette_covers(subsystem=..., contract=..., tier=..., priority=...)` (e.g. `priority="P1"` or `10`; orders within a wave only, never filters).
- **Do** assert concrete **expectations** (`marionette_sim.expect.*` or `marionette_expect.*`), not just "did not raise" (`testing.require_expectations: warn|error`).
- **Do** wrap every Tier 2 and Tier 3 test in `with marionette_sim.isolation_scope({...}):` so robots teleport to deterministic start poses with zeroed velocity and clean trajectory history—keep one scenario per test so `evidence.mp4`, `expectations.json`, and `steps.json` stay unambiguous.
- **Do** wrap every sim phase in `with marionette_sim.step("label"):` (with `set_total_steps(N)`) or execute multi-stage missions via `marionette_sim.run_sequence(seq)`—this drives post-step invariants, 10 Hz motion capture, smooth non-blocking transition ribbons, and per-step evidence attribution.
- **Do** isolate physical hardware tests under `tier="hil"` (`--tier hil`), enforce `max_response_latency_ms`, and always close transports / return hardware to safe-idle in `try / finally`.
- **Don't** use `time.sleep()` in tests or harnesses; synchronize sim tests exclusively via `/clock` (`wait_sim` / `wait_until`).
- **Don't** cheat test tiers: never import robot controllers/nodes or manually `.step()` them inside a `tier=2` or `tier=3` test body, and never use `marionette_sim` as a decorative prop. Direct class/function calls belong in `tier="unit"`.
- **Don't** present mocked/offline runs (including `FakeSimBackend` or `FakeHilTransport`) as live Gazebo/ROS 2 or physical hardware verification—disclose offline backends explicitly.
- **Do** treat **Unit + Tier 1** (`--tier unit`, `--tier 1`) as the fast, zero-Gazebo CI gate, and **Tier 2 + Tier 3** (`--tier 2`, `--tier 3`, `--chaos`) as the high-fidelity local/pre-merge simulation gate with real sensors (e.g., RGB cameras, odometry, physics) and closed-loop robot recovery—never strip sensors or bypass live relays just to shave seconds off Tier 2/3.

## Tier Selection & Evidence Matrix

| Test Type | `tier` | Primary Fixtures / APIs | Isolation & Step Mechanism | Evidence Output |
| :--- | :--- | :--- | :--- | :--- |
| **Unit** | `"unit"` | Direct imports, `marionette_expect` | Pure function/class call; no ROS/Gazebo | `expectations.json` |
| **Tier 1 (Bag/Mock)** | `1` | `MarionetteBagHelper`, `NetworkFaultEngine`, `marionette_assert`, `marionette_expect` | Load deterministic recording/clip; zero Gazebo | `expectations.json` |
| **Tier 1 Perception** | `1` | `BoundingBox`, `marionette_expect.perception_detections(...)` | Frame pairs `(gt, pred)` + `image_size` + optional raw boxes | Perception Inspector (`evidence_sheet.svg`/`.png`, `evidence.mp4`) |
| **Tier 2 (Subsystem)** | `2` | `marionette_sim`, `marionette_topics` | `isolation_scope({...})` + `set_total_steps(N)` + `step("...")` | 2D tactical sheet, 10 Hz motion MP4, `steps.json`, invariants |
| **Tier 3 (Mission)** | `3` | `marionette_sim`, `marionette_topics`, `evaluate_budgets` | `isolation_scope({...})` for all robots + `run_sequence(seq)` | Multi-robot tactical sheet, stage timings, forensics, budgets |
| **HIL (Bench/MCU)** | `"hil"` | `HilReplaySession`, `SerialHilTransport` / `UdpHilTransport`, `marionette_expect` | `--tier hil` + `try / finally` close + deterministic clip | Latency/deadline `expectations.json` + replay report |

## Reference Boilerplate

### 1. Unit Test (`tier="unit"`)

Test pure algorithms, state machines, and math with zero ROS/Gazebo and explicit expected values:

```python
@marionette_covers("control", "hold_no_drift", tier="unit", priority="P0")
def test_unit_dock_controller_estop_zeros_output(marionette_expect) -> None:
    ctrl = DockMissionController(target_xy=(1.0, 0.0))
    ctrl.estop()
    marionette_expect.equals("stage", ctrl.stage, "SAFE_IDLE")
    marionette_expect.equals("cmd_vel", ctrl.step(dt=0.1), (0.0, 0.0))
```

### 2. Tier 1 Test (`tier=1`, bag / replay / mock)

Replay deterministic recorded clips and inject network faults with `NetworkFaultEngine`—no Gazebo required (see `marionette-testing-chaos` for all 6 chaos domains):

```python
from romarionette.core.sim.chaos import NetworkFaultConfig, NetworkFaultEngine


@marionette_covers("localization", "odom_bag_replay", tier=1, priority="P0")
def test_odom_bag_replay(marionette_assert, marionette_expect) -> None:
    bag = MarionetteBagHelper(load_recorded_events(clip_path))
    marionette_expect.metric_in_range("sim_duration_s", bag.sim_duration_s(), 1.0, 60.0, unit="s")
    marionette_assert.assert_in_range(len(bag.filter_topic("/odom")), 4, 10000, label="odom_msgs")
    marionette_assert.assert_trajectory_rmse(
        estimated_poses, truth_poses, max_pos_rmse_m=0.05, max_yaw_rmse_rad=0.05
    )

    net = NetworkFaultEngine(
        NetworkFaultConfig(latency_ms=25.0, jitter_ms=5.0, drop_rate=0.2, seed=42)
    )
    outcomes = [net.apply(float(i) * 0.1, f"msg-{i}") for i in range(10)]
    marionette_expect.that(
        "chaos_drops_observed",
        any(len(deliveries) == 0 for deliveries in outcomes),
        expected=">= 1 dropped packet",
        actual=str(net.engine.stats.counts.get("network_dropped", 0)),
    )
```

### 3. Tier 1 Perception Test (`tier=1`, vision / detection / tracking)

Use `marionette_expect.perception_detections(...)` to verify Precision, Recall, IoU, and ID switches **and** emit the visual Perception Inspector (boxes + metrics panel):

```python
@marionette_covers("vision", "beacon_occlusion_merge", tier=1, priority="P1")
def test_beacon_occlusion_merge(marionette_expect) -> None:
    frames = [
        (
            [BoundingBox(10, 10, 80, 80, cls="beacon", track_id=1)],
            [BoundingBox(10, 10, 80, 80, cls="beacon", score=0.95, track_id=1)],
        ),
        (
            [BoundingBox(14, 12, 84, 82, cls="beacon", track_id=1)],
            [BoundingBox(14, 12, 84, 82, cls="beacon", score=0.93, track_id=1)],
        ),
    ]
    metrics = marionette_expect.perception_detections(
        frames,
        min_precision=0.9,
        min_recall=0.9,
        max_id_switches=0,
        image_size=(160, 120),
        raw_boxes_per_frame=[
            [(10, 10, 40, 80), (50, 10, 80, 80)],
            [(14, 12, 44, 82), (54, 12, 84, 82)],
        ],
        label="beacon_occlusion_merge",
    )
    assert metrics["beacon"].id_switches == 0
```

### 4. Tier 2 Test (`tier=2`, warm Gazebo black-box control)

Isolate one behavior per test, set step count upfront, wait for post-teleport reset and fresh samples (never stale pre-teleport poses), and assert expectations inside each `step()`:

```python
@marionette_covers("control", "approach_dock_zone", tier=2, priority="P1")
def test_approach_dock_zone(marionette_sim, marionette_topics) -> None:
    odom_topic = marionette_topics["odom"]
    marionette_sim.set_total_steps(2)
    with marionette_sim.isolation_scope({"rover_beta": Pose(0.0, 0.0, 0.15, 0.0)}):
        with marionette_sim.step("approach dock zone"):
            marionette_sim.wait_for_topic(odom_topic, timeout_s=5.0)
            marionette_sim.wait_until(
                lambda: (
                    (p := marionette_sim._backend.pose("rover_beta")) is not None
                    and abs(p.x) <= 0.15
                ),
                sim_timeout_s=5.0,
                description="rover_beta reset near (0,0)",
            )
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
        with marionette_sim.step("hold and check odom health"):
            marionette_sim.wait_sim(0.05)
            marionette_sim.wait_until(
                lambda: (
                    (age := marionette_sim._backend.topic_age_s(odom_topic)) is not None
                    and age <= 0.05
                ),
                sim_timeout_s=2.0,
                description=f"fresh {odom_topic} sample (<= 50ms)",
            )
            with marionette_sim.expect.soft():
                marionette_sim.expect.topic_hz(odom_topic, min_hz=10.0)
                marionette_sim.expect.latency_within(odom_topic, max_ms=50.0)
                marionette_sim.expect.no_drift("rover_beta", duration_s=1.0, max_drift_m=0.02)
```

### 5. Tier 3 Test (`tier=3`, full-stack multi-robot mission)

Isolate **all** participating robots, define explicit stages and steps on `marionette_sim.sequence()`, and run via `marionette_sim.run_sequence(seq)` so every step gets transition ribbons, motion capture, and stage timings:

```python
@marionette_covers("mission", "full_docking_mission", tier=3, priority="P2")
def test_full_docking_mission(marionette_sim, marionette_topics) -> None:
    odom_topic = marionette_topics["odom"]
    with marionette_sim.isolation_scope(
        {
            "rover_alpha": Pose(0.0, 1.0, 0.15, 0.0),
            "rover_beta": Pose(0.0, 0.0, 0.15, 0.0),
        }
    ):
        seq = (
            marionette_sim.sequence()
            .stage("readiness")
            .step("wait_odom", lambda: marionette_sim.wait_for_topic(odom_topic, timeout_s=5.0))
            .stage("approach")
            .step(
                "drive_to_dock",
                lambda: marionette_sim.wait_until(
                    lambda: (
                        (p := marionette_sim._backend.pose("rover_beta")) is not None
                        and abs(p.x - 1.0) <= 0.03
                    ),
                    sim_timeout_s=15.0,
                    description="rover_beta reaching dock zone",
                ),
            )
            .stage("hold")
            .step(
                "station_hold",
                lambda: (
                    marionette_sim.zero_cmd_vel(),
                    marionette_sim.expect.no_drift("rover_beta", duration_s=1.0, max_drift_m=0.02),
                ),
            )
        )
        stages = marionette_sim.run_sequence(seq)
        marionette_sim.expect.metric_in_range(
            "approach_sim_s", stages["approach"], 0.01, 20.0, unit="s"
        )
        marionette_sim.expect.log_absent("FATAL")
        forensics = marionette_sim.capture_forensics(["rover_alpha", "rover_beta"])
        assert float(forensics["sim_time"]) > 0.0
```

### 6. HIL Test (`tier="hil"`, deterministic MCU / bench replay)

Run physical UART (`SerialHilTransport`) or desk loopback (`UdpHilTransport`) replays strictly under `--tier hil`, always closing the transport in `try / finally`. Use `FakeHilTransport` only for offline protocol tests and disclose it explicitly:

```python
@marionette_covers("firmware", "mcu_command_latency", tier="hil", priority="P0")
def test_hil_mcu_latency_bounds(marionette_expect) -> None:
    events = load_recorded_events(clip_path)
    transport = SerialHilTransport(
        "/dev/ttyUSB0", baudrate=115200
    )  # or UdpHilTransport(host, port)
    try:
        report = HilReplaySession(transport, events, max_response_latency_ms=25.0).run()
    finally:
        transport.close()

    marionette_expect.equals("missed_deadlines", report.missed_deadlines, 0)
    marionette_expect.equals("received_all", report.received_count, report.sent_count)
    marionette_expect.metric_in_range("max_latency_ms", report.max_latency_ms, 0.0, 25.0, unit="ms")
```

## Expectations, A/B Compare & Visual Evidence

- **Post-step invariants** (run automatically on `step()` / `run_sequence()`): `clock_advancing`, `no_fatal_ros_logs` (after `bringup_grace_sim_s`), optional `min_rtf`, and `max_pose_jump_m`.
- **`expect.*` API:** `pose`, `truth_vs_estimated`, `no_drift`, `moving`, `topic_hz`, `latency_within`, `rtf_above`, `log_absent`, `metric_in_range`, `perception_detections`, `equals`, `that`, and `with expect.soft():` to collect all failures in a step instead of stopping at the first.
- **Early-abort wait:** `wait_until(pred, sim_timeout_s=10.0, fail_log="FATAL", stuck_fn=..., stuck_s=1.5)`.
- **Interleaved A/B compare:** `romarionette compare --base-ref main --cand-ref HEAD --rounds 3` (Student-t 95% CI; offline via `--base-dir`/`--cand-dir`).
- **Visual evidence:** Always writes zero-dep `evidence_sheet.svg` + `raw_frames/frames_meta.json`. Opt into `evidence_sheet.png` + `evidence.mp4` via `--render-media` or offline `romarionette render <bundle_dir>` (requires `romarionette[media]` + `ffmpeg`).

## Required Verification Command

```bash
uv run pytest -q
# Physical bench / MCU replay only:
uv run romarionette test --tier hil
```
