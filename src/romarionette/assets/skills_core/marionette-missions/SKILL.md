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

- **Do** structure missions as named `ScenarioSequence` stages with explicit sim-time checkpoints and transition timeouts.
- **Do** record stage durations and gate regressions against `PerformanceBudgetsConfig` and `.marionette/benchmark_ledger.jsonl`.
- **Do** support clean abort/preemption paths returning the robot to a safe idle state.
- **Don't** synchronize mission phases with wall-clock `time.sleep()` or unbounded retry loops.
- **Don't** couple onboard mission state machines to `import romarionette`.

## Reference Boilerplate

```python
from romarionette.core import PerformanceBudgetsConfig
from romarionette.core.profiler import TelemetrySample, evaluate_budgets
from romarionette.pytest_plugin.markers import marionette_covers


@marionette_covers(subsystem="missions", contract="mission.end_to_end", tier=3, priority="P2")
def test_mission_stage_budgets(marionette_sim) -> None:
    timings = (
        marionette_sim.sequence()
        .stage("approach")
        .step("transit", lambda: marionette_sim.wait_sim(1.0))
        .run(marionette_sim.sim_time)
    )
    marionette_sim.record_metric("approach_sim_s", float(timings[0]["sim_time_s"]))
    breaches = evaluate_budgets(
        [TelemetrySample(sim_time=1.0, wall_time=1.0, stage="approach", rtf=0.95)],
        PerformanceBudgetsConfig(min_rtf=0.8),
    )
    assert breaches == []
```

## Required Verification Command

```bash
uv run pytest -q tests/
```
