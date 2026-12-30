---
name: marionette-models-inspo
description: >-
  Use when pinning ML model artifacts, evaluating detection metrics, or consulting
  .marionette/refs patterns
---

# ML Models & Reference Patterns Skill

## Trigger Scope

Activate when registering ML model artifacts in `marionette.yaml`, evaluating detection/tracking metrics, or consulting `.marionette/refs/` reference templates.

## Hard Constraints (Do / Don't)

- **Do** pin every model in `marionette.yaml` (`models.<name>`) with `path`, `sha256`, `runtime`, `input_size`, and `classes`.
- **Do** validate detection and tracking regressions offline via `evaluate_detections` without requiring Gazebo.
- **Do** keep `romarionette` core free of heavy ML dependencies (`torch`, `ultralytics`); isolate inference to robot nodes or `[ml]` extras.
- **Don't** edit read-only synced files under `.marionette/refs/`; place project-specific skills in `.agents/skills/<your-skill>/SKILL.md`.
- **Don't** swap model weights or class ID mappings without updating pinned hashes and contract tests.

## Reference Boilerplate

```python
from romarionette.core.perception_eval import BoundingBox, evaluate_detections
from romarionette.pytest_plugin.markers import marionette_covers


@marionette_covers(subsystem="perception", contract="perc.model_eval", tier=1, priority="P1")
def test_detector_precision_recall() -> None:
    gt = [BoundingBox(10.0, 10.0, 50.0, 50.0, cls="cone", track_id=1)]
    pred = [BoundingBox(12.0, 11.0, 49.0, 49.0, cls="cone", score=0.95, track_id=1)]
    metrics = evaluate_detections([(gt, pred)], iou_threshold=0.5)
    assert metrics["cone"].precision == 1.0
    assert metrics["cone"].recall == 1.0
```

## Required Verification Command

```bash
uv run pytest -q tests/
```
