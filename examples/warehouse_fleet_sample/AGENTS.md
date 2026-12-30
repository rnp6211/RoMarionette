# Warehouse Fleet Sample — Agent Guardrails

- Keep the 4-bucket layout (`src/shared/`, `src/robot_1/`, `src/robot_2/`, `src/sim/`). Never add `sim/` or `ros_gz_*` deps to `shared/` or robot packages.
- Use `/clock` sim-time only — no `time.sleep()` or `create_wall_timer()` in robot nodes or tests.
- Keep `tests/test_tier2_control.py` 100% black-box via `marionette_sim` (zero direct controller imports or manual `.step()` loops). Put direct object tests in `tests/test_unit_fleet.py`.

<!-- MARIONETTE:START -->
## Marionette Workspace Context

- **Workspace Role:** `robot`
- **Active Target Profile:** `humble-fortress`
- **Reference Index:** `.marionette/refs/INDEX.md`
- **CLI Reference:** `.marionette/refs/romarionette/CLI_REFERENCE.md`
- **Docker Blueprints:** `.marionette/refs/romarionette/docker/`
- **Example Workspaces:** `.marionette/refs/romarionette/examples/`

### Architecture & Engineering Guardrails

- **Control Plane vs. Data Plane:** Never `import romarionette` inside robot runtime nodes; integrate via `marionette.yaml` / `marionette-client.yaml`.
- **4-Bucket Layout:** Place ROS 2 packages under `src/shared/`, `src/sim/`, or per-robot buckets (`src/robot_1/`, `src/robot_2/`). Only `src/sim/` may depend on Gazebo (`ros_gz_*`, `gazebo_*`).
- **Sim-Time Only:** Never use `time.sleep()`, `datetime.now()`, or `create_wall_timer()` in sim/test harnesses or robot nodes; bind to `/clock` sim-time (`use_sim_time:=true`).
- **Single Source of Truth (SSoT):** Declare topics in `marionette.yaml` under `topics:`; consume `marionette_topics` or `.marionette/generated/marionette_topics.py` instead of hardcoding strings.
- **Step-by-Step Adoption:** Start with `.agents/skills/marionette-guide/SKILL.md` for full migration, Docker, and hardware export workflows.

### Testing & Integrity Rules

- **Strict phase separation:** Never modify test files and production code in the same task unless explicitly told to do so (`marionette-update-tests` for Phase A Red; `marionette-audit-diff` before merge).
- **Stop and propose:** If an existing test appears outdated or contradicts the spec during an implementation task, STOP immediately without editing the test. Explain the conflict and wait for approval.
- **No implementation shortcuts:** Never hardcode test fixture values, branch on test/CI env vars (`PYTEST`, `CI`, `MOCK`), reference `chaos` topics in robot nodes, or swallow errors with silent `except: pass`.
- **No cheating test tiers:** Unit + Tier 1 are the fast zero-Gazebo CI gate; Tier 2 and Tier 3 MUST be black-box via `marionette_sim` (`isolation_scope`, `step()`, `expect.*`). Never import robot nodes directly or call manual `.step()` loops in Tier 2/3 tests.
- **Required verification:** Run `romarionette audit`, `romarionette coverage`, and the full test suite before claiming completion. Do not cherry-pick subsets.
- **Honest reporting:** List exact files changed and any failing, skipped, or offline/mocked tests.

### Quick CLI Reference

| Command | Purpose |
| --- | --- |
| `romarionette` / `romarionette ui` | Launch Textual cockpit (6-tab Robot or 4-tab Client) |
| `romarionette ready [--ci]` | Hydrate refs, sync skills, run codegen, and run `doctor` |
| `romarionette doctor [--profile sim\|hw]` | Verify manifest, managed blocks, skills, SSoT, or hardware |
| `romarionette sync` | Compile SSoT manifests into ROS/MCU/JSON/TS bindings |
| `romarionette audit [--changed]` | Run static AST, QoS, SDF, 4-bucket, and anti-cheat checks |
| `romarionette coverage` | Verify `@marionette_covers` covers every contract |
| `romarionette test [--tier ...] [--chaos ...]` | Run wave-scheduled tests with profiling & artifacts |
| `romarionette compare --chaos-a ... --chaos-b ...` | Interleaved A/B comparison with Student-t 95% CI |
| `romarionette render <bundle_dir>` | Offline render `evidence_sheet.png` and `evidence.mp4` |
| `romarionette export --all --format bundle\|docker` | Export isolated hardware bundle or Docker context |
| `romarionette deploy --all --execute` | Rootless SSH atomic deploy with rollback |
| `romarionette pipeline --stages ...` | Continuous Sim -> HIL -> Export -> Deploy pipeline |
| `romarionette refs sync` | Sync ROS/Gazebo, `deps/`, CLI ref, Docker & example blueprints |
| `romarionette skills check` | Verify `.agents/skills` and `.claude/skills` freshness |

### Skill Routing Table

| Skill | Scope | Path |
| --- | --- | --- |
| `marionette-artifact-debugging` | Use when triaging failing or slow Marionette runs with diagnosis.json, forensics, logs, and flamegraphs | `.agents/skills/marionette-artifact-debugging/SKILL.md` |
| `marionette-audit-diff` | Audit git diff for test cheating, weakened assertions, robot chaos leaks, and hardcoded shortcuts | `.agents/skills/marionette-audit-diff/SKILL.md` |
| `marionette-client-web` | Use when building or testing Python or TypeScript Client GCS apps, control leases, dead-man heartbeats, agent chaos, and mock-agent teleop | `.agents/skills/marionette-client-web/SKILL.md` |
| `marionette-control` | Use when modifying closed-loop controllers, actuator state machines, safety watchdogs, or control subsystem contracts | `.agents/skills/marionette-control/SKILL.md` |
| `marionette-dev` | Use when contributing to RoMarionette core, CLI, TUI, pytest plugin, and repository guardrails | `.agents/skills/marionette-dev/SKILL.md` |
| `marionette-guide` | Use for the comprehensive Marionette adoption guide covering migration, SSoT, Docker environments, testing, artifacts, hardware export, and CLI | `.agents/skills/marionette-guide/SKILL.md` |
| `marionette-hardware` | Export strictly isolated 1-to-n robot hardware bundles, run manifest-wired HIL checks, deploy via rootless SSH with rollback, and aggregate unified Sim-to-Physical debug reports. | `.agents/skills/marionette-hardware/SKILL.md` |
| `marionette-missions` | Use when building multi-stage autonomous missions, behavior trees, and Tier 3 sequences | `.agents/skills/marionette-missions/SKILL.md` |
| `marionette-models-inspo` | Use when pinning ML model artifacts, evaluating detection metrics, harvesting anomalies, or consulting .marionette/refs patterns | `.agents/skills/marionette-models-inspo/SKILL.md` |
| `marionette-movement` | Use when modifying chassis kinematics, drivetrain drivers, cmd_vel bounds, or wheel odometry | `.agents/skills/marionette-movement/SKILL.md` |
| `marionette-navigation` | Use when working on SLAM, localization, TF trees, costmaps, or path planners | `.agents/skills/marionette-navigation/SKILL.md` |
| `marionette-refs-lookup` | Use when looking up ROS 2, dependency, CLI, Docker, example, or RoMarionette APIs in .marionette/refs/ | `.agents/skills/marionette-refs-lookup/SKILL.md` |
| `marionette-testing` | Use when writing, organizing, or debugging Marionette unit, Tier 1, Tier 1 perception, Tier 2, Tier 3, or HIL tests: isolated scopes, step evidence, expectations, invariants, @marionette_covers contracts, and /clock sim-time waits | `.agents/skills/marionette-testing/SKILL.md` |
| `marionette-testing-chaos` | Use when writing or running deterministic fault-injection chaos tests across all 6 chaos domains (network/agent-link, perception, physics/sensors, actuation, process/compute-stress, Gazebo environment), configuring chaos.profiles, ROS 2 topic relays, @marionette_chaos, --chaos, or clean-vs-chaos compare | `.agents/skills/marionette-testing-chaos/SKILL.md` |
| `marionette-update-tests` | Update or add tests in strict Phase A (Red) mode without touching production source files | `.agents/skills/marionette-update-tests/SKILL.md` |
| `marionette-vision` | Use when modifying camera, depth, point-cloud, or perception nodes, perception evaluation, and vision contracts | `.agents/skills/marionette-vision/SKILL.md` |
<!-- MARIONETTE:END -->
