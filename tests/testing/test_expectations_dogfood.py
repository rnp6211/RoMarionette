"""End-to-end mutation / bug-injection self-tests for expectations, invariants, evidence & A/B."""

from __future__ import annotations

import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from romarionette.core.testing.compare import run_ab_comparison
from romarionette.core.testing.orchestrator import TestRunOutcome
from romarionette.core.workspace.schema import MarionetteConfig, TargetConfig


def _write_manifest(ws: Path, *, require_expectations: str = "error") -> Path:
    manifest = ws / "marionette.yaml"
    manifest.write_text(
        f"""version: 1
project: dogfood_sim
target:
  profile: humble-fortress
  ubuntu: "22.04"
  ros_distro: humble
  gazebo: fortress
testing:
  require_expectations: {require_expectations}
  invariants:
    enabled: true
    clock_advancing: true
    no_fatal_ros_logs: true
    bringup_grace_sim_s: 3.0
""",
        encoding="utf-8",
    )
    return manifest


def _run_pytest_case(
    ws: Path, test_code: str, *, artifact_dir: Path
) -> subprocess.CompletedProcess[str]:
    test_file = ws / "test_dogfood_case.py"
    test_file.write_text(test_code, encoding="utf-8")
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            str(test_file),
            f"--marionette-manifest={ws / 'marionette.yaml'}",
            f"--marionette-artifact-dir={artifact_dir}",
            "-q",
        ],
        cwd=ws,
        check=False,
        capture_output=True,
        text=True,
    )


def test_dogfood_healthy_mission_writes_clean_evidence(tmp_path: Path) -> None:
    _write_manifest(tmp_path)
    art = tmp_path / "art_ok"
    proc = _run_pytest_case(
        tmp_path,
        """
from romarionette.core.sim.bridge import Pose

def test_healthy_dock(marionette_sim):
    marionette_sim._backend.sim_t = 4.0
    marionette_sim._backend.topic_hz = {"/odom": 20.0}
    marionette_sim._backend.logs = ["[t=1.00] [WARN] [bringup]: waiting for clock"]
    marionette_sim.set_total_steps(2)
    with marionette_sim.step("approach"):
        marionette_sim.wait_sim(0.2)
        marionette_sim._backend.poses["rover"] = Pose(1.0, 0.0, 0.0, 0.0)
        marionette_sim.expect.pose("rover", Pose(1.0, 0.0, 0.0, 0.0), xy_tol=0.03)
        marionette_sim.expect.topic_hz("/odom", min_hz=10.0)
    with marionette_sim.step("hold"):
        marionette_sim.expect.no_drift("rover", duration_s=0.3, max_drift_m=0.01)
        marionette_sim.expect.log_absent("FATAL", ignore_bringup_s=3.0)
""",
        artifact_dir=art,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    exp = json.loads((art / "expectations.json").read_text(encoding="utf-8"))
    assert exp["summary"]["total"] == 4
    assert exp["summary"]["failed"] == 0
    assert (art / "steps.json").is_file()
    svg = (art / "evidence_sheet.svg").read_text(encoding="utf-8")
    ET.fromstring(svg)
    assert "#ef4444" not in svg
    diag = json.loads((art / "diagnosis.json").read_text(encoding="utf-8"))
    assert diag["categories"] == ["HEALTHY"]


def test_dogfood_injected_drift_fails_with_crimson_evidence_and_root_cause(tmp_path: Path) -> None:
    _write_manifest(tmp_path)
    art = tmp_path / "art_drift"
    proc = _run_pytest_case(
        tmp_path,
        """
from romarionette.core.sim.bridge import Pose

def test_drifting_dock(marionette_sim):
    marionette_sim._backend.sim_t = 4.0
    marionette_sim.set_total_steps(1)
    with marionette_sim.step("approach"):
        marionette_sim.wait_sim(0.2)
        marionette_sim._backend.poses["rover"] = Pose(1.12, 0.0, 0.0, 0.0)
        marionette_sim.expect.pose("rover", Pose(1.0, 0.0, 0.0, 0.0), xy_tol=0.03)
""",
        artifact_dir=art,
    )
    assert proc.returncode != 0
    diag = json.loads((art / "diagnosis.json").read_text(encoding="utf-8"))
    assert "EXPECTATION_FAILED" in diag["categories"]
    svg = (art / "evidence_sheet.svg").read_text(encoding="utf-8")
    ET.fromstring(svg)
    assert "#ef4444" in svg
    assert "EXPECTED" in svg
    assert "ACTUAL" in svg
    card = (art / "root_cause_card.txt").read_text(encoding="utf-8")
    assert "EXPECTED:" in card
    assert "ACTUAL:" in card


def test_dogfood_injected_fatal_after_bringup_fails_invariant(tmp_path: Path) -> None:
    _write_manifest(tmp_path)
    art = tmp_path / "art_fatal"
    proc = _run_pytest_case(
        tmp_path,
        """
from romarionette.core.sim.bridge import Pose

def test_fatal_after_grace(marionette_sim):
    marionette_sim._backend.sim_t = 4.0
    marionette_sim._backend.logs = []
    with marionette_sim.step("drive"):
        marionette_sim.wait_sim(0.2)
        marionette_sim._backend.poses["rover"] = Pose(1.0, 0.0, 0.0, 0.0)
        marionette_sim.expect.pose("rover", Pose(1.0, 0.0, 0.0, 0.0), xy_tol=0.05)
        marionette_sim._backend.logs.append("[t=4.15] [FATAL] [ctrl]: watchdog")
""",
        artifact_dir=art,
    )
    assert proc.returncode != 0
    diag = json.loads((art / "diagnosis.json").read_text(encoding="utf-8"))
    assert "INVARIANT_VIOLATION" in diag["categories"]


def test_dogfood_hollow_test_fails_under_error_policy(tmp_path: Path) -> None:
    _write_manifest(tmp_path, require_expectations="error")
    art = tmp_path / "art_hollow"
    proc = _run_pytest_case(
        tmp_path,
        """
def test_hollow(marionette_sim):
    marionette_sim.wait_sim(0.1)
""",
        artifact_dir=art,
    )
    assert proc.returncode != 0
    exp = json.loads((art / "expectations.json").read_text(encoding="utf-8"))
    assert exp["has_expectations"] is False


def test_dogfood_ab_regression_detected_across_3_rounds(tmp_path: Path) -> None:
    cfg = MarionetteConfig(
        version=1,
        project="dogfood_ab",
        target=TargetConfig(
            profile="humble-fortress",
            ubuntu="22.04",
            ros_distro="humble",
            gazebo="fortress",
        ),
    )

    def fake_run(
        ws: Path, _cfg: MarionetteConfig, run_cfg: object, **_kwargs: object
    ) -> TestRunOutcome:
        out_dir = Path(run_cfg.output_dir)  # type: ignore[attr-defined]
        out_dir.mkdir(parents=True, exist_ok=True)
        is_base = "baseline" in str(out_dir)
        sim_t = 5.0 if is_base else 6.5
        (out_dir / "summary.json").write_text(
            json.dumps({"passed": True, "sim_time_s": sim_t}),
            encoding="utf-8",
        )
        return TestRunOutcome(
            exit_code=0,
            domain_id=101,
            cases=[],
            regressions=[],
            budget_breaches=[],
            artifact_dir=out_dir,
            root_cause_card=None,
        )

    with patch("romarionette.core.testing.compare.run_test_session", side_effect=fake_run):
        rep = run_ab_comparison(tmp_path, cfg, rounds=3, output_dir=tmp_path / "cmp")

    assert rep.verdict == "REGRESSED"
    assert any(m.ci_available for m in rep.metrics)
