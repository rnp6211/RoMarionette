---
name: marionette-refs-lookup
description: >-
  Use when looking up ROS 2, dependency, CLI, Docker, example, or RoMarionette
  APIs in .marionette/refs/
---

# Reference Lookup Skill

## Trigger Scope
Use this skill whenever you need to verify:
- ROS 2 / Gazebo Fortress/Harmonic/Jetty headers, `.msg`, `.srv`, or `.action` definitions
- Project dependency refs under `.marionette/refs/deps/` (e.g. `ros2_common_interfaces`, `ros2_rclpy`, `ros_gz`)
- Exact `romarionette` CLI commands and flags in `.marionette/refs/romarionette/CLI_REFERENCE.md`
- Installed `romarionette` Python APIs (`core/`, `agent/`, `pytest_plugin/`, `cli/`)
- Docker dev/test/ROS-Gazebo/client/TUI blueprints in `.marionette/refs/romarionette/docker/`
- Complete reference projects in `.marionette/refs/romarionette/examples/`

## Hard Constraints (Do / Don't)
- **DO** read `.marionette/refs/INDEX.md` first before guessing ROS 2 or Marionette APIs from memory.
- **DO** check `.marionette/refs/romarionette/CLI_REFERENCE.md` for exact command names and option flags.
- **DO** inspect `.marionette/refs/romarionette/core/sim/` (`backends.py`, `chaos_session.py`, `sim_helper.py`, `sessions.py`) for exact harness signatures.
- **DO** copy Docker patterns from `.marionette/refs/romarionette/docker/` (`Dockerfile`, `Dockerfile.ros`, `docker-compose.yml`) and the 3 example `docker-compose.yml` files.
- **DON'T** edit files inside `.marionette/refs/` — they are locked read-only and rebuilt by `romarionette refs sync`.
- **DON'T** assume an API exists in `humble-fortress` without checking the hydrated headers or `.msg`/`.srv` definitions.

## Reference Boilerplate
```bash
# Re-hydrate ROS 2 headers (when inside a ROS environment), deps, CLI ref, Docker & examples
romarionette refs sync

# Browse the generated 4-section index
cat .marionette/refs/INDEX.md

# Check CLI commands and options
head -n 80 .marionette/refs/romarionette/CLI_REFERENCE.md

# Inspect Docker & example blueprints
ls .marionette/refs/romarionette/docker/
ls .marionette/refs/romarionette/examples/
```

## Required Verification Command
```bash
romarionette refs sync && test -f .marionette/refs/INDEX.md && test -f .marionette/refs/romarionette/CLI_REFERENCE.md
```
