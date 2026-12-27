---
name: marionette-vision
description: >-
  Use when modifying camera, depth, point-cloud, or perception nodes and vision
  contracts
---

# Vision & Perception Skill

## Trigger Scope

Activate when modifying ROS 2 camera, depth, point-cloud, or computer-vision nodes, perception launch configs, or perception subsystem contracts in `marionette.yaml`.

## Hard Constraints (Do / Don't)

- **Do** stamp every perception output with the input sensor message header (`header.stamp`) from `/clock` sim-time.
- **Do** declare bounded frame-rate and latency expectations in `marionette.yaml` contracts and tag tests with `@marionette.covers("<contract_id>")`.
- **Do** keep heavy ML dependencies (`torch`, `ultralytics`) out of `romarionette` core; keep target robot perception isolated on the data plane.
- **Don't** use `time.sleep()` to wait for camera frames or TF transforms; use sim-time readiness probes.
- **Don't** couple robot perception nodes to `import romarionette`.

## Reference Boilerplate

```python
import pytest


@pytest.mark.covers("perc.camera_rate")
def test_camera_frame_stamps_monotonic(sim_clock, image_probe) -> None:
    frames = image_probe.collect(count=3, timeout_sim_s=5.0)
    stamps = [frame.header.stamp for frame in frames]
    assert stamps == sorted(stamps)
```

## Required Verification Command

```bash
uv run pytest -q tests/
```
