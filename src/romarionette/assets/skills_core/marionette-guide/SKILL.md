---
name: marionette-guide
description: >-
  Use for the comprehensive Marionette adoption guide covering migration, SSoT,
  Docker environments, testing, artifacts, hardware export, and CLI
---

# Marionette Project Adoption & Usage Guide

Comprehensive reference for developers and LLM agents working in a Marionette-managed ROS 2 or Client PWA project.

## Trigger Scope
- Migrating an existing ROS 2 or client repository to RoMarionette step by step.
- Setting up, configuring, or modifying `marionette.yaml` (including `chaos.profiles`, `robots`, `refs.sources`) or `marionette-client.yaml`.
- Running Docker dev, testing, live Gazebo E2E, client CI, or TUI environments.
- Writing or running Unit, Tier 1, Tier 2, Tier 3, or HIL tests (route fault-injection tests to **`marionette-testing-chaos`**).
- Reading forensic artifacts, profiling budgets, or exporting hardware bundles.

## Hard Constraints (Do / Don't)
- **Single Source of Truth (SSoT):** Define topic paths in `marionette.yaml` under `topics:`. Never hardcode topic strings in Tier 2/3 tests; consume the `marionette_topics` pytest fixture or `.marionette/generated/marionette_topics.py`.
- **Control Plane vs. Data Plane:** Never `import romarionette` inside target robot runtime nodes.
- **Bucketed Package Boundaries:** Keep `src/shared/` and per-robot buckets (`src/<robot>/`) free of simulation dependencies (`ros_gz_*`, `gazebo_*`, `src/sim/`). Only `src/sim/` may reference Gazebo.
- **Sim-Time Only:** Never use `time.sleep()`, `datetime.now()`, or `create_wall_timer()` in robotics nodes or test harnesses. Bind to `/clock` sim-time (`use_sim_time:=true`) and `marionette_sim.wait_sim()` / `wait_until()`.
- **No Cheating Test Tiers:** Tier 2 and Tier 3 tests MUST be 100% black-box via `marionette_sim`. Never import robot node/controller classes directly or call manual `.step()` loops inside Tier 2/3 test files.
- **Static Audit & Anti-Cheat Guardrails:** Avoid forbidden heavy imports (`torch`, `ultralytics`, `matplotlib`) in runtime nodes; gate debug image publishers with `if pub.get_subscription_count() > 0:`; use `qos_profile_sensor_data` (`BEST_EFFORT`) for high-rate sensors; use primitive `<collision>` geometry in SDF/URDF files; zero `chaos`/`odom_is_slipped`/`romarionette` references in robot buckets; zero env sniffing (`PYTEST`/`CI`/`MOCK`); zero silent `except: pass`.
- **Cross-Agent Guard Hooks:** Set `audit.install_agent_hooks: true` (and optional `audit.lock_tests: true`) in `marionette.yaml` so `romarionette ready` installs `romarionette guard-hook` non-destructively. Use **`marionette-update-tests`** for Phase A (Red) tests and **`marionette-audit-diff`** before merging.
- **Git vs. Gitignored:** Commit `marionette.yaml`, `marionette-client.yaml`, `.agents/skills/<your-skill>/`, `calibrations/`, `AGENTS.md`, and `CLAUDE.md`. Never commit `.marionette/`, `.agents/skills/marionette-*/`, generated `.claude/skills/` mirrors, or `dist/`.

## Step-by-Step Existing-Project Migration Playbook

1. **Install RoMarionette from Git** (choose base, selective extras, or `[all]`):
   ```bash
   uv add "romarionette[all] @ git+https://github.com/rnp6211/RoMarionette.git@v0.1.0"
   # Or minimal core only:
   uv add "romarionette @ git+https://github.com/rnp6211/RoMarionette.git@v0.1.0"
   ```
2. **Organize ROS 2 packages into the bucketed workspace layout:**
   - `src/shared/` — pure common messages/utilities
   - `src/sim/` — Gazebo worlds, launch files, `ros_gz_bridge`, simulation-only configs
   - `src/<robot>/` (one bucket per robot in `robots:`, defaulting to `<robot_id>` or `workspace_bucket`) — deployable robot runtime packages
3. **Initialize the manifest & managed host files:**
   ```bash
   romarionette init --role robot --target humble-fortress
   # For companion client workspaces:
   romarionette init --role client --lang python   # or --lang typescript
   ```
4. **Declare topics, subsystems, contracts, models, `refs.sources`, and `robots` in `marionette.yaml`.**
   Consult `.marionette/refs/romarionette/examples/warehouse_fleet_sample/marionette.yaml` as a working template.
5. **Hydrate workspace refs, skills, SSoT codegen, and run health checks:**
   ```bash
   romarionette ready
   romarionette sync
   romarionette doctor --profile sim
   ```
6. **Pass static audit and start adding layered tests:**
   ```bash
   romarionette audit
   romarionette coverage
   ```
   - `tier="unit"` & `tier=1`: fast zero-Gazebo CI gate
   - `tier=2` & `tier=3`: black-box Gazebo verification via `marionette_sim`
   - `tier="hil"`: bench/MCU replay via `marionette_hil`
7. **Adopt Docker Blueprints:** Inspect `.marionette/refs/romarionette/docker/` (`Dockerfile`, `Dockerfile.ros`, `docker-compose.yml`) and the example `docker-compose.yml` files under `.marionette/refs/romarionette/examples/` to mirror clean `dev`, `e2e`, `ros-e2e`, `client-ci`, and `tui` profiles.
8. **Enable Hardware Export & CI/CD Pipeline:**
   ```bash
   romarionette doctor --profile hw --robot <id>
   romarionette export --all --format bundle --verify
   romarionette deploy --all --dry-run
   romarionette pipeline --stages preflight,sim,hil,export,deploy --format docker
   ```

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
```

### 2. Black-Box Tier 2/3 Test with `marionette_sim` & `marionette_topics`
```python
from romarionette.core.sim.bridge import Pose
from romarionette.pytest_plugin.markers import marionette_covers


@marionette_covers("control", "approach_dock_zone", tier=2)
def test_approach_dock_zone(marionette_sim, marionette_topics) -> None:
    odom_topic = marionette_topics["odom"]
    marionette_sim.set_total_steps(1)
    with marionette_sim.isolation_scope({"rover_beta": Pose(0.0, 0.0, 0.15, 0.0)}):
        with marionette_sim.step("approach dock zone"):
            marionette_sim.wait_until(
                lambda: (
                    (p := marionette_sim._backend.pose("rover_beta")) is not None
                    and abs(p.x - 1.0) <= 0.03
                ),
                sim_timeout_s=10.0,
                description="rover_beta reaching dock zone",
            )
            marionette_sim.expect.pose("rover_beta", Pose(1.0, 0.0, 0.15, 0.0), xy_tol=0.03)
            marionette_sim.expect.topic_hz(odom_topic, min_hz=10.0)
            marionette_sim.expect.latency_within(odom_topic, max_ms=50.0)
```

### 3. CLI & Docker Quick Reference
- Full CLI options: `.marionette/refs/romarionette/CLI_REFERENCE.md`
- Core commands: `ui`, `init`, `ready`, `doctor`, `sync`, `audit`, `coverage`, `test`, `compare`, `render`, `replay`, `harvest`, `agent`, `mock-agent`, `export`, `deploy`, `pipeline`, `refs sync`, `skills list|sync|check`, `guard-hook`.
- Docker profiles: `dev`, `e2e`, `client-ci`, `ros-e2e`, `ros-client`, `ros-python-client`, `tui`.

## Required Verification Command
```bash
romarionette ready --ci && romarionette audit && romarionette coverage && romarionette skills check
```
