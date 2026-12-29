"""Unit tests for BaselineDiff metric regression comparison and BenchmarkLedger I/O."""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from romarionette.core.artifacts.ledger import BaselineDiff, BenchmarkLedger, MetricDiff


def test_metric_diff_is_frozen_with_default_reason() -> None:
    diff = MetricDiff(
        test_name="nav_smoke",
        metric="rtf_mean",
        baseline=0.90,
        candidate=0.95,
        delta=0.05,
        rel_delta=0.05 / 0.90,
        status="improved",
    )

    assert diff.reason == ""
    with pytest.raises(FrozenInstanceError):
        diff.status = "unchanged"  # type: ignore[misc]


def test_baseline_diff_compare_rtf_mean_statuses() -> None:
    baseline = {
        "t_improved": {"rtf_mean": 0.80},
        "t_unchanged_up": {"rtf_mean": 1.00},
        "t_unchanged_boundary": {"rtf_mean": 1.00},
        "t_regressed": {"rtf_mean": 1.00},
    }
    candidate = {
        "t_improved": {"rtf_mean": 0.92},
        "t_unchanged_up": {"rtf_mean": 1.03},
        "t_unchanged_boundary": {"rtf_mean": 0.95},
        "t_regressed": {"rtf_mean": 0.90},
    }

    diffs = {d.test_name: d for d in BaselineDiff.compare(baseline, candidate)}

    assert diffs["t_improved"].status == "improved"
    assert diffs["t_improved"].delta == pytest.approx(0.12)
    assert diffs["t_improved"].rel_delta == pytest.approx(0.15)

    assert diffs["t_unchanged_up"].status == "unchanged"
    assert diffs["t_unchanged_boundary"].status == "unchanged"

    assert diffs["t_regressed"].status == "regressed"
    assert diffs["t_regressed"].delta == pytest.approx(-0.10)
    assert diffs["t_regressed"].rel_delta == pytest.approx(-0.10)


def test_baseline_diff_compare_sim_time_s_respects_min_abs_and_rel() -> None:
    baseline = {
        "short_jitter": {"sim_time_s": 10.0},
        "long_within_rel": {"sim_time_s": 100.0},
        "true_regression": {"sim_time_s": 20.0},
        "true_improvement": {"sim_time_s": 20.0},
    }
    candidate = {
        "short_jitter": {"sim_time_s": 11.0},  # +10% rel, but only +1.0s < 1.5s min_abs
        "long_within_rel": {"sim_time_s": 104.0},  # +4.0s > 1.5s, but +4% <= 5% max_rel
        "true_regression": {"sim_time_s": 22.0},  # +10% > 5% AND +2.0s > 1.5s
        "true_improvement": {"sim_time_s": 17.0},  # -15% > 5% AND -3.0s > 1.5s
    }

    diffs = {d.test_name: d for d in BaselineDiff.compare(baseline, candidate)}

    assert diffs["short_jitter"].status == "unchanged"
    assert diffs["long_within_rel"].status == "unchanged"
    assert diffs["true_regression"].status == "regressed"
    assert diffs["true_improvement"].status == "improved"


def test_baseline_diff_compare_fallback_new_missing_and_custom_thresholds() -> None:
    baseline = {
        "existing": {"rss_mb": 100.0, "pose_error_m": 1.0, "dropped_metric": 5.0},
        "removed_test": {"rss_mb": 50.0},
    }
    candidate = {
        "existing": {"rss_mb": 110.0, "pose_error_m": 1.25, "added_metric": 3.0},
        "brand_new_test": {"rss_mb": 40.0},
    }

    diffs = {(d.test_name, d.metric): d for d in BaselineDiff.compare(baseline, candidate)}

    # Fallback default: lower_is_better, max_rel_regression=0.15
    assert diffs[("existing", "rss_mb")].status == "unchanged"
    assert diffs[("existing", "pose_error_m")].status == "regressed"

    assert diffs[("existing", "added_metric")].status == "new"
    assert diffs[("existing", "added_metric")].baseline is None
    assert diffs[("existing", "added_metric")].candidate == 3.0
    assert diffs[("existing", "added_metric")].delta is None
    assert diffs[("existing", "added_metric")].rel_delta is None

    assert diffs[("existing", "dropped_metric")].status == "missing"
    assert diffs[("existing", "dropped_metric")].baseline == 5.0
    assert diffs[("existing", "dropped_metric")].candidate is None
    assert diffs[("existing", "dropped_metric")].delta is None
    assert diffs[("existing", "dropped_metric")].rel_delta is None

    assert diffs[("brand_new_test", "rss_mb")].status == "new"
    assert diffs[("removed_test", "rss_mb")].status == "missing"

    # Custom threshold override: higher_is_better with tighter 5% tolerance on custom_score
    custom_diffs = BaselineDiff.compare(
        {"t": {"custom_score": 10.0}},
        {"t": {"custom_score": 11.0}},
        thresholds={"custom_score": {"higher_is_better": 1.0, "max_rel_regression": 0.05}},
    )
    assert len(custom_diffs) == 1
    assert custom_diffs[0].status == "improved"


def test_baseline_diff_zero_baseline_handling() -> None:
    diffs = {
        d.metric: d
        for d in BaselineDiff.compare(
            {"t": {"err_zero_same": 0.0, "err_zero_worse": 0.0}},
            {"t": {"err_zero_same": 0.0, "err_zero_worse": 0.5}},
        )
    }

    assert diffs["err_zero_same"].status == "unchanged"
    assert diffs["err_zero_same"].rel_delta == 0.0
    assert diffs["err_zero_worse"].status == "regressed"
    assert diffs["err_zero_worse"].rel_delta is None


def test_benchmark_ledger_missing_corrupt_and_append_read_all(tmp_path: Path) -> None:
    ledger_path = tmp_path / ".marionette" / "nested" / "benchmark_ledger.jsonl"
    ledger = BenchmarkLedger(ledger_path)

    # Missing file returns empty list.
    assert ledger.read_all() == []

    first = {"test_name": "nav_smoke", "git_commit": "abc1111", "metrics": {"rtf_mean": 0.90}}
    second = {"test_name": "nav_smoke", "git_commit": "def2222", "metrics": {"rtf_mean": 0.95}}
    ledger.append(first)
    ledger.append(second)

    assert ledger_path.is_file()
    assert ledger.read_all() == [first, second]

    # Inject blank, corrupt JSON, and non-dict JSON lines; valid lines must still load.
    with ledger_path.open("a", encoding="utf-8") as handle:
        handle.write("\n   \n{not-valid-json\n[1, 2, 3]\n")
    third = {"test_name": "docking", "git_commit": "ghi3333", "metrics": {"sim_time_s": 8.5}}
    ledger.append(third)

    assert ledger.read_all() == [first, second, third]


def test_benchmark_ledger_summarize_trend_markdown_filtering_and_last_n(tmp_path: Path) -> None:
    ledger = BenchmarkLedger(tmp_path / "ledger.jsonl")

    empty_table = ledger.summarize_trend()
    assert "|" in empty_table
    assert "---" in empty_table

    entries: list[dict[str, object]] = [
        {
            "test_name": "nav_smoke",
            "git_commit": "c1",
            "status": "passed",
            "metrics": {"rtf_mean": 0.85, "sim_time_s": 14.0},
        },
        {
            "test_name": "other_test",
            "git_commit": "c2",
            "status": "failed",
            "metrics": {"rtf_mean": 0.50, "sim_time_s": 99.0},
        },
        {
            "test_name": "nav_smoke",
            "git_commit": "c3",
            "status": "passed",
            "metrics": {"rtf_mean": 0.91, "sim_time_s": 13.0},
        },
        {
            "test_name": "nav_smoke",
            "git_commit": "c4",
            "status": "passed",
            "metrics": {"rtf_mean": 0.94, "sim_time_s": 12.25},
        },
    ]
    for entry in entries:
        ledger.append(entry)

    filtered = ledger.summarize_trend(test_name="nav_smoke", last_n=2)
    lines = filtered.splitlines()
    assert lines[0].startswith("|")
    assert "---" in lines[1]
    assert "other_test" not in filtered
    assert "c1" not in filtered
    assert "c3" in filtered
    assert "c4" in filtered
    assert "rtf_mean" in lines[0]
    assert "sim_time_s" in lines[0]
    assert "0.910" in filtered
    assert "12.250" in filtered

    # Verify JSON serialization integrity of appended entries.
    raw_lines = [line for line in ledger.path.read_text(encoding="utf-8").splitlines() if line]
    assert len(raw_lines) == 4
    assert json.loads(raw_lines[-1])["git_commit"] == "c4"
