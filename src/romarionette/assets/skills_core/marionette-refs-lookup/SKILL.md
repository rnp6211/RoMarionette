---
name: marionette-refs-lookup
description: >-
  Use when looking up ROS 2, dependency, or RoMarionette APIs in .marionette/refs/
---

# Reference Lookup Skill (`refs_lookup.md`)

## Trigger Scope
Use this skill whenever you need to verify:
- ROS 2 / Gazebo Fortress/Harmonic/Jetty headers, `.msg`, `.srv`, or `.action` definitions
- Installed `romarionette` Python APIs (`core/`, `agent/`, `pytest_plugin/`)
- Target profile compatibility (`humble-fortress`, `jazzy-harmonic`, `lyrical-jetty`)

## Hard Constraints (Do / Don't)
- **DO** read `.marionette/refs/INDEX.md` first before guessing ROS 2 or Marionette APIs from memory.
- **DO** inspect `.marionette/refs/romarionette/` for exact `romarionette` signatures (`harness.py`, `protocol.py`, `profiler.py`, `recorder.py`).
- **DON'T** edit files inside `.marionette/refs/` — they are locked read-only and rebuilt by `romarionette refs sync`.
- **DON'T** assume an API exists in `humble-fortress` without checking the hydrated headers or `.msg`/`.srv` definitions.

## Reference Boilerplate
```bash
# Re-hydrate ROS 2 headers (when inside a ROS environment) + romarionette self-refs
romarionette refs sync

# Browse the generated index
cat .marionette/refs/INDEX.md

# Inspect a Marionette helper API directly from refs
ls .marionette/refs/romarionette/core/
```

## Required Verification Command
```bash
romarionette refs sync && test -f .marionette/refs/INDEX.md && test -d .marionette/refs/romarionette/core
```
