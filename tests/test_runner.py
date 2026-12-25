"""Unit tests for RoMarionette wave scheduling, domain allocation, filtering, and ScenarioSequence."""

from unittest.mock import patch

import pytest

from romarionette.core.runner import (
    WAVE_ORDER,
    ScenarioSequence,
    TestCaseSpec,
    allocate_domain_id,
    filter_by_changed_packages,
    filter_by_tier,
    schedule_waves,
)


def test_allocate_domain_id_is_deterministic_and_in_range() -> None:
    first = allocate_domain_id("worker-alpha")
    second = allocate_domain_id("worker-alpha")
    assert first == second
    assert 100 <= first < 200

    custom = allocate_domain_id("worker-beta", base=40, span=10)
    assert 40 <= custom < 50
    assert custom == allocate_domain_id("worker-beta", base=40, span=10)

    for idx in range(50):
        allocated = allocate_domain_id(f"seed-{idx}", base=10, span=25)
        assert 10 <= allocated < 35


def test_allocate_domain_id_defaults_to_pid_and_validates_bounds() -> None:
    with patch("romarionette.core.runner.os.getpid", return_value=4242):
        pid_id = allocate_domain_id()
        assert 100 <= pid_id < 200
        assert pid_id == allocate_domain_id("4242")

    with pytest.raises(ValueError):
        allocate_domain_id("seed", span=0)
    with pytest.raises(ValueError):
        allocate_domain_id("seed", base=-1)


def test_filter_by_tier_ignores_priority() -> None:
    cases = [
        TestCaseSpec(id="unit_p0", tier="unit", priority=0),
        TestCaseSpec(id="unit_p3", tier="unit", priority=999),
        TestCaseSpec(id="sim1_p0", tier=1, priority=0),
        TestCaseSpec(id="sim1_p2", tier=1, priority=50),
        TestCaseSpec(id="sim2_p1", tier=2, priority=10),
        TestCaseSpec(id="hil_p3", tier="hil", priority=100),
    ]

    assert filter_by_tier(cases, None) == cases
    assert [c.id for c in filter_by_tier(cases, "unit")] == ["unit_p0", "unit_p3"]
    assert [c.id for c in filter_by_tier(cases, 1)] == ["sim1_p0", "sim1_p2"]
    assert [c.id for c in filter_by_tier(cases, "hil")] == ["hil_p3"]


def test_schedule_waves_groups_and_sorts_by_priority_then_id() -> None:
    cases = [
        TestCaseSpec(id="z_fast", tier=1, priority=50, wave="mutating-fast"),
        TestCaseSpec(id="a_fast", tier=1, priority=50, wave="mutating-fast"),
        TestCaseSpec(id="b_fast_high", tier=1, priority=10, wave="mutating-fast"),
        TestCaseSpec(id="r_late", tier=1, priority=100, wave="readonly-parallel"),
        TestCaseSpec(id="r_early", tier=1, priority=0, wave="readonly-parallel"),
        TestCaseSpec(id="s_only", tier=3, priority=25, wave="mutating-slow"),
    ]

    scheduled = schedule_waves(cases)
    assert tuple(scheduled.keys()) == WAVE_ORDER
    assert [c.id for c in scheduled["readonly-parallel"]] == ["r_early", "r_late"]
    assert [c.id for c in scheduled["mutating-fast"]] == ["b_fast_high", "a_fast", "z_fast"]
    assert [c.id for c in scheduled["mutating-slow"]] == ["s_only"]


def test_schedule_waves_preserves_empty_buckets_and_rejects_unknown_wave() -> None:
    scheduled = schedule_waves([TestCaseSpec(id="only_ro", tier=1, wave="readonly-parallel")])
    assert tuple(scheduled.keys()) == WAVE_ORDER
    assert [c.id for c in scheduled["readonly-parallel"]] == ["only_ro"]
    assert scheduled["mutating-fast"] == []
    assert scheduled["mutating-slow"] == []

    with pytest.raises(ValueError, match="Unknown wave"):
        schedule_waves([TestCaseSpec(id="bad", tier=1, wave="invalid-wave")])


def test_filter_by_changed_packages_selects_affected_cases() -> None:
    cases = [
        TestCaseSpec(id="nav_only", tier=1, packages=("nav_pkg",)),
        TestCaseSpec(id="multi", tier=2, packages=("perception_pkg", "control_pkg")),
        TestCaseSpec(id="loc_only", tier=1, packages=("loc_pkg",)),
        TestCaseSpec(id="global_case", tier="unit", packages=()),
    ]

    selected = filter_by_changed_packages(cases, {"nav_pkg", "control_pkg"})
    assert [c.id for c in selected] == ["nav_only", "multi"]

    empty_changed = filter_by_changed_packages(cases, set())
    assert [c.id for c in empty_changed] == ["global_case"]


def test_scenario_sequence_records_sim_time_per_stage_with_fake_clock() -> None:
    sim_clock = 10.0
    events: list[str] = []

    def fake_clock() -> float:
        return sim_clock

    def advance(dt: float, tag: str) -> None:
        nonlocal sim_clock
        events.append(tag)
        sim_clock += dt

    seq = (
        ScenarioSequence()
        .stage("bringup")
        .step("spawn", lambda: advance(1.5, "spawn"))
        .step("ready", lambda: advance(0.5, "ready"))
        .stage("navigation")
        .step("goal", lambda: advance(3.25, "goal"))
    )

    timings = seq.run(fake_clock)
    assert events == ["spawn", "ready", "goal"]
    assert timings == [
        {"stage": "bringup", "sim_time_s": pytest.approx(2.0)},
        {"stage": "navigation", "sim_time_s": pytest.approx(3.25)},
    ]


def test_scenario_sequence_validation_and_empty_run() -> None:
    assert ScenarioSequence().run(lambda: 0.0) == []

    with pytest.raises(ValueError, match="stage"):
        ScenarioSequence().step("orphan", lambda: None)

    with pytest.raises(ValueError, match="Stage name"):
        ScenarioSequence().stage("")
