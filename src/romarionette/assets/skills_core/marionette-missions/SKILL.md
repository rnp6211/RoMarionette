---
name: marionette-missions
description: >-
  Use when building multi-stage autonomous missions, behavior trees, and Tier 3
  sequences
---

# Missions & Behavior Orchestration Skill

## Trigger Scope

Activate when building multi-stage autonomous missions, behavior trees, state machines, or end-to-end Tier 3 `ScenarioSequence` workflows.

## Hard Constraints (Do / Don't)

- **Do** isolate all participating robots in `isolation_scope({...})` and structure missions as named `marionette_sim.sequence()` stages executed via `marionette_sim.run_sequence(seq)`.
- **Do** record stage durations with `expect.metric_in_range(...)` and gate regressions against `PerformanceBudgetsConfig` and `.marionette/benchmark_ledger.jsonl` (via `romarionette compare` / `romarionette test --trend`).
- **Do** support clean abort/preemption paths returning the robot to a safe idle state.
- **Don't** synchronize mission phases with wall-clock `time.sleep()` or unbounded retry loops.
- **Don't** couple onboard mission state machines to `import romarionette`.

## Reference Boilerplate

```python
from romarionette.core.artifacts.profiler import TelemetrySample, evaluate_budgets
from romarionette.core.workspace.schema import PerformanceBudgetsConfig
from romarionette.pytest_plugin.markers import marionette_covers


@marionette_covers("mission", "full_docking_mission", tier=3, priority="P2")
def test_mission_stage_budgets(marionette_sim) -> None:
    seq = (
        marionette_sim.sequence()
        .stage("approach")
        .step("transit", lambda: marionette_sim.wait_sim(1.0))
    )
    stages = marionette_sim.run_sequence(seq)
    marionette_sim.expect.metric_in_range("approach_sim_s", stages["approach"], 0.1, 20.0, unit="s")
    breaches = evaluate_budgets(
        [TelemetrySample(sim_time=1.0, wall_time=1.0, stage="approach", rtf=0.95)],
        PerformanceBudgetsConfig(min_rtf=0.8),
    )
    assert breaches == []
```

## Required Verification Command

```bash
uv run romarionette coverage && uv run pytest -v
```
