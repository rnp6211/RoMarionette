---
name: marionette-vision
description: >-
  Use when modifying camera, depth, point-cloud, or perception nodes,
  perception evaluation, and vision contracts
---

# Vision & Perception Skill

## Trigger Scope

Activate when modifying ROS 2 camera, depth, point-cloud, or computer-vision nodes, perception launch configs, Tier 1 perception evaluations, or vision subsystem contracts in `marionette.yaml`.

## Hard Constraints (Do / Don't)

- **Do** stamp every perception output with the input sensor message header (`header.stamp`) from `/clock` sim-time.
- **Do** consume topic names from `marionette_topics` / `marionette.yaml` and tag tests with `@marionette_covers(subsystem, contract, tier=...)`.
- **Do** use `qos_profile_sensor_data` (`BEST_EFFORT`) for high-rate camera/image subscriptions and gate debug image publishers with `if pub.get_subscription_count() > 0:`.
- **Do** validate detection, occlusion merging, and ID-switch metrics offline using `marionette_expect.perception_detections(...)` and `BoundingBox`.
- **Do** keep heavy ML dependencies (`torch`, `ultralytics`) out of `romarionette` core and out of restricted robot runtime buckets (`audit.forbidden_imports.runtime`).
- **Don't** use `time.sleep()` to wait for camera frames or TF transforms; use `marionette_sim.wait_until(..., sim_timeout_s=...)`.
- **Don't** couple robot perception nodes to `import romarionette` or reference `chaos` topics inside robot code.

## Reference Boilerplate

### Tier 1 Perception Evaluation with Visual Inspector
```python
from romarionette.core.testing.perception_eval import BoundingBox
from romarionette.pytest_plugin.markers import marionette_covers


@marionette_covers("vision", "beacon_occlusion_merge", tier=1, priority="P0")
def test_beacon_occlusion_merge(marionette_expect) -> None:
    frames = [
        (
            [BoundingBox(10.0, 10.0, 80.0, 80.0, cls="beacon", track_id=1)],
            [BoundingBox(10.0, 10.0, 80.0, 80.0, cls="beacon", score=0.95, track_id=1)],
        ),
    ]
    metrics = marionette_expect.perception_detections(
        frames,
        min_precision=0.9,
        min_recall=0.9,
        max_id_switches=0,
        image_size=(160, 120),
        label="beacon_occlusion_merge",
    )
    assert metrics["beacon"].id_switches == 0
```

For synthetic occlusion, brightness, noise, and detection split chaos tests, see **`marionette-testing-chaos`** (`ImageChaosMutator`, `DetectionChaosMutator`).

## Required Verification Command

```bash
uv run romarionette audit && uv run pytest -v
```
