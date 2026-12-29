"""Unit tests for artifact bundle reporting, root-cause cards, and anomaly harvesting."""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from romarionette.core.artifacts.reporter import (
    RunSummary,
    format_root_cause_card,
    harvest_anomalies,
    write_artifact_bundle,
)


def test_run_summary_is_frozen_and_has_defaults() -> None:
    summary = RunSummary(suite="nav_smoke", passed=True, git_commit="abc1234")

    assert summary.suite == "nav_smoke"
    assert summary.passed is True
    assert summary.git_commit == "abc1234"
    assert summary.model_sha256 is None
    assert summary.sim_time_s == 0.0
    assert summary.failure_reason is None
    assert summary.last_transitions == []

    with pytest.raises(FrozenInstanceError):
        summary.passed = False  # type: ignore[misc]


def test_write_artifact_bundle_without_perception(tmp_path: Path) -> None:
    output_dir = tmp_path / "artifacts" / "run_01"
    summary = RunSummary(
        suite="localization <sim>",
        passed=False,
        git_commit="deadbeef",
        model_sha256="sha256-model-001",
        sim_time_s=12.5,
        failure_reason='TF timeout & "odom" stalled <node>',
        last_transitions=["IDLE -> INIT", "INIT -> NAV <error>"],
    )
    timeline: list[dict[str, object]] = [
        {"t_sim": 0.0, "event": "boot"},
        {"t_sim": 12.5, "event": "fail", "detail": "odom timeout"},
    ]

    artifacts = write_artifact_bundle(output_dir, summary, timeline)

    assert set(artifacts.keys()) == {
        "summary.json",
        "timeline.jsonl",
        "diagnosis.json",
        "report.html",
    }
    assert "perception_eval.json" not in artifacts
    assert not (output_dir / "perception_eval.json").exists()

    summary_data = json.loads(artifacts["summary.json"].read_text(encoding="utf-8"))
    assert summary_data == {
        "suite": "localization <sim>",
        "passed": False,
        "git_commit": "deadbeef",
        "model_sha256": "sha256-model-001",
        "sim_time_s": 12.5,
        "failure_reason": 'TF timeout & "odom" stalled <node>',
        "last_transitions": ["IDLE -> INIT", "INIT -> NAV <error>"],
    }

    timeline_lines = artifacts["timeline.jsonl"].read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in timeline_lines] == timeline

    report_html = artifacts["report.html"].read_text(encoding="utf-8")
    assert "<table" in report_html
    assert "localization &lt;sim&gt;" in report_html
    assert "TF timeout &amp; &quot;odom&quot; stalled &lt;node&gt;" in report_html
    assert "INIT -&gt; NAV &lt;error&gt;" in report_html
    assert "<node>" not in report_html


def test_write_artifact_bundle_with_perception_and_empty_timeline(tmp_path: Path) -> None:
    output_dir = tmp_path / "run_02"
    summary = RunSummary(suite="perception", passed=True, git_commit="1234567")
    perception: dict[str, object] = {"mAP": 0.91, "classes": ["cone", "rover"]}

    artifacts = write_artifact_bundle(output_dir, summary, [], perception=perception)

    assert set(artifacts.keys()) == {
        "summary.json",
        "timeline.jsonl",
        "diagnosis.json",
        "report.html",
        "perception_eval.json",
    }
    assert artifacts["timeline.jsonl"].read_text(encoding="utf-8") == ""
    assert json.loads(artifacts["perception_eval.json"].read_text(encoding="utf-8")) == perception


def test_format_root_cause_card_with_and_without_replay() -> None:
    failed_summary = RunSummary(
        suite="nav_stress",
        passed=False,
        git_commit="cafe123",
        sim_time_s=42.25,
        failure_reason="Costmap inflation exceeded budget",
        last_transitions=["BOOT", "PLAN", "RECOVER", "ABORT"],
    )

    card_with_replay = format_root_cause_card(
        failed_summary,
        replay_path=".marionette/runs/run_99/trace.jsonl",
    )
    assert "nav_stress" in card_with_replay
    assert "FAILED" in card_with_replay
    assert "Costmap inflation exceeded budget" in card_with_replay
    assert "BOOT" in card_with_replay
    assert "ABORT" in card_with_replay
    assert "romarionette replay .marionette/runs/run_99/trace.jsonl" in card_with_replay

    passed_summary = RunSummary(suite="smoke", passed=True, git_commit="beef000")
    card_without_replay = format_root_cause_card(passed_summary)
    assert "smoke" in card_without_replay
    assert "PASSED" in card_without_replay
    assert "romarionette replay" not in card_without_replay


def test_harvest_anomalies_deduplicates_by_sha256_and_handles_missing(tmp_path: Path) -> None:
    artifact_dir = tmp_path / "run_a"
    dest_dir = tmp_path / "harvested"

    assert harvest_anomalies(artifact_dir, dest_dir) == []

    snapshots_dir = artifact_dir / "snapshots"
    snapshots_dir.mkdir(parents=True)
    (snapshots_dir / "a_first.png").write_bytes(b"same-image-bytes")
    (snapshots_dir / "b_duplicate.png").write_bytes(b"same-image-bytes")
    (snapshots_dir / "c_unique.png").write_bytes(b"different-image-bytes")

    copied_first = harvest_anomalies(artifact_dir, dest_dir)
    assert [p.name for p in copied_first] == ["a_first.png", "c_unique.png"]
    assert all(p.parent == dest_dir for p in copied_first)
    assert (dest_dir / "a_first.png").read_bytes() == b"same-image-bytes"
    assert (dest_dir / "c_unique.png").read_bytes() == b"different-image-bytes"
    assert not (dest_dir / "b_duplicate.png").exists()

    # Re-harvesting the same snapshots or another dir with identical bytes copies nothing new.
    assert harvest_anomalies(artifact_dir, dest_dir) == []

    artifact_dir_b = tmp_path / "run_b"
    snapshots_b = artifact_dir_b / "snapshots"
    snapshots_b.mkdir(parents=True)
    (snapshots_b / "a_first.png").write_bytes(b"brand-new-bytes-same-filename")
    (snapshots_b / "d_dup_from_run_a.png").write_bytes(b"different-image-bytes")

    copied_second = harvest_anomalies(artifact_dir_b, dest_dir)
    assert len(copied_second) == 1
    assert copied_second[0].read_bytes() == b"brand-new-bytes-same-filename"
    assert (dest_dir / "a_first.png").read_bytes() == b"same-image-bytes"
