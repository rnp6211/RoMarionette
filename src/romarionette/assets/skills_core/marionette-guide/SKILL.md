---
name: marionette-guide
description: >-
  Use for the comprehensive Marionette adoption guide covering SSoT, testing,
  artifacts, and CLI
---

# Marionette Project Adoption & Usage Guide

Comprehensive reference for developers and LLM agents working in a Marionette-managed ROS 2 or Client PWA project.

## Trigger Scope
- Setting up, configuring, or modifying `marionette.yaml` (including optional `chaos.profiles`) or `marionette-client.yaml`.
- Writing or running Unit, Tier 1, Tier 2, Tier 3, or HIL tests with `romarionette` / `pytest` (route fault-injection and `@marionette_chaos` tests to **`marionette-testing-chaos`**).
- Reading forensic artifacts, profiling budgets, or debugging simulation failures.
- Adding new ROS 2 nodes, topics, contracts, or deployment targets in a 4-bucket workspace.

## Hard Constraints (Do / Don't)
- **Single Source of Truth (SSoT):** Define topic paths in `marionette.yaml` under `topics:`. Do not hardcode topic strings in Tier 2/3 tests; consume the `marionette_topics` pytest fixture or generated `.marionette/generated/marionette_topics.py`.
- **4-Bucket Package Boundaries:** Keep `src/shared/`, `src/robot_1/`, `src/robot_2/` free of simulation dependencies (`ros_gz_*`, `gazebo_*`, `src/sim/`). Only `src/sim/` may reference Gazebo.
- **Sim-Time Only:** Never use `time.sleep()`, `datetime.now()`, or `create_wall_timer()` in robotics nodes or test harnesses. Use `/clock` sim-time (`use_sim_time:=true`) and `marionette_sim.wait_sim()` / `wait_until()`.
- **No Cheating Test Tiers:** Tier 2 and Tier 3 tests MUST be 100% black-box via `marionette_sim`. Never import robot node/controller classes directly or call manual `.step()` loops inside Tier 2/3 test files.
- **Static Audit Guardrails:** Avoid forbidden heavy imports (`torch`, `ultralytics`, `matplotlib`) in runtime nodes; gate debug image publishers with `if pub.get_subscription_count() > 0:`; use `qos_profile_sensor_data` (`BEST_EFFORT`) for high-rate sensors; use primitive `<collision>` geometry in SDF/URDF files.
- **Anti-Cheat & Cross-Agent Hooks:** `romarionette audit` enforces `no-chaos-leak` (zero `chaos`/`odom_is_slipped`/`romarionette` in robot buckets), `no-env-sniffing` (`PYTEST`/`CI`/`MOCK`), and `no-silent-except` (`except: pass`). Set `audit.install_agent_hooks: true`, `audit.agent_hook_targets` (`["antigravity", "claude"]` default, or `"all"` for Codex, Copilot, Cursor, OpenCode, Hermes), and optional `audit.lock_tests: true` in `marionette.yaml` so `romarionette ready` syncs `romarionette guard-hook` non-destructively. Use **`marionette-update-tests`** for Phase A (Red) tests and **`marionette-audit-diff`** before merging.
- **Git vs. Gitignored:** Commit `marionette.yaml`, `marionette-client.yaml`, `.agents/skills/` (your own skills), `calibrations/`, `AGENTS.md`, and `CLAUDE.md`. Never commit `.marionette/refs/`, `.agents/skills/marionette-*/`, generated `.claude/skills/` mirrors, `.marionette/skills_manifest.json`, `.marionette/generated/`, `.marionette/artifacts/`, or `.marionette/client_dist/`.

## Reference Boilerplate

### 1. SSoT `topics:` & Contracts in `marionette.yaml`
```yaml
topics:
  clock: "/clock"
  odom: "/odom"
  beacons: "/vision/beacons"
  cmd_vel: "/cmd_vel"

subsystems:
  control:
    packages: ["dock_control"]
    inputs: ["/odom", "/vision/beacons"]
    outputs: ["/cmd_vel"]
    contracts:
      - id: approach_dock_zone
        required_tier: 2
        priority: P0
        wave: mutating-fast

# Optional: 6-domain fault-injection profiles (see marionette-testing-chaos)
chaos:
  profiles:
    floor_slip:
      seed: 42
      physics:
        odom_slip: {linear_scale: 0.7, drift_std_per_m: 0.01}
```

### 2. Black-Box Tier 2/3 Test with `marionette_sim` & `marionette_topics`
```python
from romarionette.core.sim_bridge import Pose
from romarionette.pytest_plugin.markers import marionette_covers


@marionette_covers("control", "approach_dock_zone", tier=2)
def test_approach_dock_zone(marionette_sim, marionette_topics) -> None:
    odom_topic = marionette_topics["odom"]
    with marionette_sim.isolation_scope({"rover_beta": Pose(0.0, 0.0, 0.15, 0.0)}):
        marionette_sim.wait_until(
            lambda: (
                (p := marionette_sim._backend.pose("rover_beta")) is not None
                and abs(p.x - 1.0) <= 0.03
            ),
            sim_timeout_s=10.0,
            description="rover_beta reaching dock zone",
        )
        marionette_sim.assert_pose_within("rover_beta", Pose(1.0, 0.0, 0.15, 0.0), xy_tol=0.03)
        marionette_sim.assert_topic_hz(odom_topic, min_hz=10.0)
        marionette_sim.assert_latency_within(odom_topic, max_ms=50.0)
```

### 3. Pytest Flags & Forensic Artifact Bundle
```bash
pytest \
  --marionette-manifest=marionette.yaml \
  --marionette-backend=ros2 \
  --marionette-progress=on \
  --marionette-artifact-dir=.marionette/artifacts/run_$(date -u +%Y%m%d_%H%M%S)
```
Generated artifact directory contents:
- `report.html` — Human-readable run summary dashboard.
- `summary.json` — Machine-readable pass/fail, commit, sim-time, transitions, and `budget_breaches`.
- `metrics.json` — Per-test metrics (Hz, latency ms, drift m, stage durations).
- `forensics.json` — Per-test entity poses, topic counts/Hz, RTF, and RSS MB.
- `timeline.jsonl` — Sim-time ordered events (`isolation_scope`, `stage_*`, `step_*`, `heartbeat`).
- `profiles/telemetry.csv` & `profiles/summary.json` — Time-series RTF/RSS/Hz telemetry.
- `junit.xml` — CI/IDE test report.

### 4. Hardware CI/CD, HIL & Isolated Export
```bash
romarionette doctor --profile hw --robot <id>
romarionette export --all --format bundle --verify
romarionette deploy --all --dry-run
romarionette pipeline --stages preflight,sim,hil,export,deploy --format docker
romarionette pipeline --merge-bundles ./r1_bundle ./r2_bundle --output ./hw_debug
```

## Required Verification Command
```bash
romarionette ready --ci && romarionette audit && romarionette coverage
```
