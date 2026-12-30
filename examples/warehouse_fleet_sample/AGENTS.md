# Warehouse Fleet Sample — Agent Guardrails

- Keep the 4-bucket layout (`src/shared/`, `src/robot_1/`, `src/robot_2/`, `src/sim/`). Never add `sim/` or `ros_gz_*` deps to `shared/` or robot packages.
- Use `/clock` sim-time only — no `time.sleep()` or `create_wall_timer()` in robot nodes or tests.
- Keep `tests/test_tier2_control.py` 100% black-box via `marionette_sim` (zero direct controller imports or manual `.step()` loops). Put direct object tests in `tests/test_unit_fleet.py`.

<!-- MARIONETTE:START -->
## Marionette Workspace Context

- **Active Target Profile:** `humble-fortress`
- **Reference Index:** `.marionette/refs/INDEX.md`

### Testing & Integrity Rules

- **Strict phase separation:** Never modify test files and production code in the same task unless explicitly told to do so.
- **Stop and propose:** If an existing test appears outdated or contradicts the spec during an implementation task, STOP immediately without editing the test. Explain the conflict and wait for approval.
- **No implementation shortcuts:** Never hardcode test fixture values, branch on test/CI env vars (`PYTEST`, `CI`, `MOCK`), reference `chaos` topics in robot nodes, or swallow errors with silent `except: pass`.
- **Required verification:** Run `romarionette audit` and the full test suite before claiming completion. Do not cherry-pick subsets.
- **Honest reporting:** List exact files changed and any failing, skipped, or offline/mocked tests.

### Skill Routing Table

| Skill | Scope | Path |
| --- | --- | --- |
| `marionette-artifact-debugging` | Use when triaging failing or slow Marionette runs with diagnosis.json, forensics, logs, and flamegraphs | `.agents/skills/marionette-artifact-debugging/SKILL.md` |
| `marionette-audit-diff` | Audit git diff for test cheating, weakened assertions, robot chaos leaks, and hardcoded shortcuts | `.agents/skills/marionette-audit-diff/SKILL.md` |
| `marionette-client-web` | Use when building or testing Client GCS PWAs, control leases, dead-man heartbeats, and mock-agent teleop | `.agents/skills/marionette-client-web/SKILL.md` |
| `marionette-control` | Use when modifying closed-loop controllers, actuator state machines, or safety watchdogs | `.agents/skills/marionette-control/SKILL.md` |
| `marionette-dev` | Use when contributing to RoMarionette core, CLI, TUI, and repository guardrails | `.agents/skills/marionette-dev/SKILL.md` |
| `marionette-guide` | Use for the comprehensive Marionette adoption guide covering SSoT, testing, artifacts, and CLI | `.agents/skills/marionette-guide/SKILL.md` |
| `marionette-hardware` | Export strictly isolated 1-to-n robot hardware bundles, run manifest-wired HIL checks, deploy via rootless SSH with rollback, and aggregate unified Sim-to-Physical debug reports. | `.agents/skills/marionette-hardware/SKILL.md` |
| `marionette-missions` | Use when building multi-stage autonomous missions, behavior trees, and Tier 3 sequences | `.agents/skills/marionette-missions/SKILL.md` |
| `marionette-models-inspo` | Use when pinning ML model artifacts, evaluating detection metrics, or consulting .marionette/refs patterns | `.agents/skills/marionette-models-inspo/SKILL.md` |
| `marionette-movement` | Use when modifying chassis kinematics, drivetrain drivers, cmd_vel bounds, or wheel odometry | `.agents/skills/marionette-movement/SKILL.md` |
| `marionette-navigation` | Use when working on SLAM, localization, TF trees, costmaps, or path planners | `.agents/skills/marionette-navigation/SKILL.md` |
| `marionette-refs-lookup` | Use when looking up ROS 2, dependency, or RoMarionette APIs in .marionette/refs/ | `.agents/skills/marionette-refs-lookup/SKILL.md` |
| `marionette-testing` | Use when writing, organizing, or debugging Marionette unit, Tier 1, Tier 1 perception, Tier 2, Tier 3, or HIL tests: isolated scopes, step evidence, expectations, invariants, @marionette_covers contracts, and /clock sim-time waits | `.agents/skills/marionette-testing/SKILL.md` |
| `marionette-testing-chaos` | Use when writing or running deterministic fault-injection chaos tests across all 6 chaos domains (network/agent-link, perception, physics/sensors, actuation, process/compute-stress, Gazebo environment), configuring chaos.profiles, ROS 2 topic relays, @marionette_chaos, --chaos, or clean-vs-chaos compare | `.agents/skills/marionette-testing-chaos/SKILL.md` |
| `marionette-update-tests` | Update or add tests in strict Phase A (Red) mode without touching production source files | `.agents/skills/marionette-update-tests/SKILL.md` |
| `marionette-vision` | Use when modifying camera, depth, point-cloud, or perception nodes and vision contracts | `.agents/skills/marionette-vision/SKILL.md` |
<!-- MARIONETTE:END -->
