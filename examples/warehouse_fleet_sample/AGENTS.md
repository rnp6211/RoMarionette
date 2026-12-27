# Warehouse Fleet Sample — Agent Guardrails

- Keep the 4-bucket layout (`src/shared/`, `src/robot_1/`, `src/robot_2/`, `src/sim/`). Never add `sim/` or `ros_gz_*` deps to `shared/` or robot packages.
- Use `/clock` sim-time only — no `time.sleep()` or `create_wall_timer()` in robot nodes or tests.
- Keep `tests/test_tier2_control.py` 100% black-box via `marionette_sim` (zero direct controller imports or manual `.step()` loops). Put direct object tests in `tests/test_unit_fleet.py`.

<!-- MARIONETTE:START -->
## Marionette Workspace Context

- **Active Target Profile:** `humble-fortress`
- **Reference Index:** `.marionette/refs/INDEX.md`

### Skill Routing Table

| Skill | Scope | Path |
| --- | --- | --- |
| `artifact_debugging.md` | Fast failure triage playbook using diagnosis.json, forensics, logs, and flamegraphs | `.marionette/skills/core/artifact_debugging.md` |
| `client_web.md` | Client PWA, control leases, dead-man heartbeats, and mock-agent teleop | `.marionette/skills/core/client_web.md` |
| `control.md` | Closed-loop controllers, actuator state machines, and safety watchdogs | `.marionette/skills/core/control.md` |
| `marionette_dev.md` | Contributing to Marionette core, CLI, and guardrails | `.marionette/skills/core/marionette_dev.md` |
| `marionette_guide.md` | Comprehensive Marionette adoption guide (SSoT, testing, artifacts, CLI) | `.marionette/skills/core/marionette_guide.md` |
| `missions.md` | Multi-stage autonomous missions, behavior trees, and Tier 3 sequences | `.marionette/skills/core/missions.md` |
| `models_inspo.md` | Pinned ML model artifacts, detection eval, and .marionette/refs patterns | `.marionette/skills/core/models_inspo.md` |
| `movement.md` | Chassis kinematics, drivetrain drivers, cmd_vel bounds, and wheel odom | `.marionette/skills/core/movement.md` |
| `navigation.md` | SLAM, localization, TF trees, costmaps, and path planners | `.marionette/skills/core/navigation.md` |
| `refs_lookup.md` | Lookup ROS 2, dependency, and RoMarionette APIs in .marionette/refs/ | `.marionette/skills/core/refs_lookup.md` |
| `testing.md` | Deterministic wave testing, @covers, and sim-time harnesses | `.marionette/skills/core/testing.md` |
| `vision.md` | Camera, depth, point-cloud, and perception nodes/contracts | `.marionette/skills/core/vision.md` |
<!-- MARIONETTE:END -->
