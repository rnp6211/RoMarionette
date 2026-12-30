---
name: marionette-models-inspo
description: >-
  Use when pinning ML model artifacts, evaluating detection metrics, harvesting
  anomalies, or consulting .marionette/refs patterns
---

# ML Models & Reference Patterns Skill

## Trigger Scope

Activate when registering ML model artifacts in `marionette.yaml`, evaluating detection/tracking metrics, harvesting failure snapshots for retraining, or consulting `.marionette/refs/` reference blueprints.

## Hard Constraints (Do / Don't)

- **Do** pin every model in `marionette.yaml` (`models.<name>`) with `path`, `sha256`, `runtime`, `input_size`, and `classes`. Both `romarionette doctor --profile hw` and `export --verify` enforce SHA-256 parity.
- **Do** validate detection and tracking regressions offline via `evaluate_detections` or `marionette_expect.perception_detections(...)` without requiring Gazebo.
- **Do** keep `romarionette` core free of heavy ML dependencies (`torch`, `ultralytics`); isolate inference to robot nodes.
- **Do** use `romarionette harvest <artifact_dir> --dest .marionette/harvest` to deduplicate anomaly snapshots for dataset retraining.
- **Don't** edit read-only synced files under `.marionette/refs/`; place project-specific skills in `.agents/skills/<your-skill>/SKILL.md`.
- **Don't** swap model weights or class ID mappings without updating pinned hashes and contract tests.

## Reference Boilerplate

```python
from romarionette.core.testing.perception_eval import BoundingBox, evaluate_detections
from romarionette.pytest_plugin.markers import marionette_covers


@marionette_covers("vision", "beacon_occlusion_merge", tier=1, priority="P1")
def test_detector_precision_recall() -> None:
    gt = [BoundingBox(10.0, 10.0, 50.0, 50.0, cls="beacon", track_id=1)]
    pred = [BoundingBox(12.0, 11.0, 49.0, 49.0, cls="beacon", score=0.95, track_id=1)]
    metrics = evaluate_detections([(gt, pred)], iou_threshold=0.5)
    assert metrics["beacon"].precision == 1.0
    assert metrics["beacon"].recall == 1.0
```

## Required Verification Command

```bash
uv run romarionette doctor --profile sim && uv run pytest -v
```
