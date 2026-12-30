"""TDD tests for CLI --chaos/--chaos-seed and clean-vs-chaos romarionette compare."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from romarionette.cli.main import app
from romarionette.core.testing.compare import (
    CompareConfig,
    normalize_chaos_axis,
    validate_compare_axes,
)
from romarionette.core.testing.orchestrator import TestRunConfig, TestRunOutcome

runner = CliRunner()


def _write_chaos_manifest(workspace: Path, *, include_profiles: bool = True) -> None:
    chaos_block = (
        """chaos:
  profiles:
    brownout:
      seed: 42
      network:
        drop_rate: 0.1
    storm:
      seed: 99
      network:
        drop_rate: 0.3
"""
        if include_profiles
        else ""
    )
    (workspace / "marionette.yaml").write_text(
        f"""version: 1
project: cli_chaos_demo
target:
  profile: humble-fortress
  ubuntu: "22.04"
  ros_distro: humble
  gazebo: fortress
test_suites:
  unit:
    runner: pytest
    packages: []
{chaos_block}""",
        encoding="utf-8",
    )


def test_cli_test_chaos_rejects_unknown_profile(tmp_path: Path) -> None:
    _write_chaos_manifest(tmp_path, include_profiles=True)

    res = runner.invoke(
        app,
        ["test", "--path", str(tmp_path), "--chaos", "nonexistent", "--dry-run"],
    )
    assert res.exit_code == 2
    combined = (res.output + "\n" + (res.stderr or "")).lower()
    assert "nonexistent" in combined
    assert "brownout" in combined
    assert "storm" in combined

    empty_ws = tmp_path / "empty_profiles"
    empty_ws.mkdir()
    _write_chaos_manifest(empty_ws, include_profiles=False)
    res_empty = runner.invoke(
        app,
        ["test", "--path", str(empty_ws), "--chaos", "brownout", "--dry-run"],
    )
    assert res_empty.exit_code == 2
    assert "brownout" in (res_empty.output + "\n" + (res_empty.stderr or "")).lower()


def test_cli_test_chaos_forwards_flags_and_seed(tmp_path: Path) -> None:
    _write_chaos_manifest(tmp_path, include_profiles=True)
    captured_cmds: list[list[str]] = []

    def fake_subprocess_runner(
        cmd: list[str], **_kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        captured_cmds.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    with patch(
        "romarionette.core.testing.runner._default_subprocess_runner",
        side_effect=fake_subprocess_runner,
    ):
        res = runner.invoke(
            app,
            [
                "test",
                "--path",
                str(tmp_path),
                "--suite",
                "unit",
                "--chaos",
                "brownout",
                "--chaos-seed",
                "1337",
            ],
        )

    assert res.exit_code == 0, res.output
    assert len(captured_cmds) == 1
    cmd = captured_cmds[0]
    assert "--marionette-chaos=brownout" in cmd
    assert "--marionette-chaos-seed=1337" in cmd

    with patch(
        "romarionette.core.testing.runner._default_subprocess_runner",
        side_effect=fake_subprocess_runner,
    ):
        res_no_seed = runner.invoke(
            app,
            ["test", "--path", str(tmp_path), "--suite", "unit", "--chaos", "brownout"],
        )

    assert res_no_seed.exit_code == 0, res_no_seed.output
    assert len(captured_cmds) == 2
    assert "--marionette-chaos=brownout" in captured_cmds[1]
    assert not any(arg.startswith("--marionette-chaos-seed") for arg in captured_cmds[1])

    cfg = TestRunConfig(chaos_profile="brownout", chaos_seed=1337)
    assert cfg.chaos_profile == "brownout"
    assert cfg.chaos_seed == 1337


def test_compare_clean_vs_chaos_single_axis(tmp_path: Path) -> None:
    _write_chaos_manifest(tmp_path, include_profiles=True)
    out_dir = tmp_path / "cmp_out"
    recorded_calls: list[tuple[str | None, int | None, str]] = []

    def fake_run_session(
        _ws: Path, _cfg: object, run_cfg: TestRunConfig, **_kwargs: object
    ) -> TestRunOutcome:
        assert run_cfg.output_dir is not None
        out = Path(run_cfg.output_dir)
        out.mkdir(parents=True, exist_ok=True)
        side = "base" if "baseline" in str(out) else "cand"
        recorded_calls.append((run_cfg.chaos_profile, run_cfg.chaos_seed, side))
        (out / "summary.json").write_text(
            json.dumps(
                {
                    "suite": "unit",
                    "passed": True,
                    "sim_time_s": 5.0,
                    "rtf_mean": 0.95,
                }
            ),
            encoding="utf-8",
        )
        return TestRunOutcome(
            exit_code=0,
            domain_id=101,
            cases=[],
            regressions=[],
            budget_breaches=[],
            artifact_dir=out,
            root_cause_card=None,
        )

    with patch("romarionette.core.testing.compare.run_test_session", side_effect=fake_run_session):
        res = runner.invoke(
            app,
            [
                "compare",
                "--path",
                str(tmp_path),
                "--chaos-a",
                "none",
                "--chaos-b",
                "brownout",
                "--rounds",
                "2",
                "--output",
                str(out_dir),
            ],
        )

    assert res.exit_code == 0, res.output
    assert recorded_calls == [
        (None, None, "base"),
        ("brownout", None, "cand"),
        (None, None, "base"),
        ("brownout", None, "cand"),
    ]
    cmp_json = json.loads((out_dir / "comparison.json").read_text(encoding="utf-8"))
    assert cmp_json["base_label"] == "clean"
    assert cmp_json["cand_label"] == "chaos:brownout"
    assert cmp_json["completed_rounds"] == 2

    assert normalize_chaos_axis("none") is None
    assert normalize_chaos_axis("NONE") is None
    assert normalize_chaos_axis("") is None
    assert normalize_chaos_axis("  brownout ") == "brownout"

    cmp_cfg = CompareConfig(chaos_a="", chaos_b="brownout")
    assert cmp_cfg.chaos_b == "brownout"


def test_compare_rejects_multi_axis_chaos_plus_profile(tmp_path: Path) -> None:
    _write_chaos_manifest(tmp_path, include_profiles=True)

    res_cfg = runner.invoke(
        app,
        [
            "compare",
            "--path",
            str(tmp_path),
            "--chaos-a",
            "none",
            "--chaos-b",
            "brownout",
            "--base-config",
            str(tmp_path / "a.yaml"),
            "--cand-config",
            str(tmp_path / "b.yaml"),
        ],
    )
    assert res_cfg.exit_code == 2
    assert "dual-axis" in (res_cfg.output + "\n" + (res_cfg.stderr or "")).lower()

    res_ref = runner.invoke(
        app,
        [
            "compare",
            "--path",
            str(tmp_path),
            "--chaos-a",
            "none",
            "--chaos-b",
            "brownout",
            "--base-ref",
            "main",
            "--cand-ref",
            "HEAD",
        ],
    )
    assert res_ref.exit_code == 2
    assert "dual-axis" in (res_ref.output + "\n" + (res_ref.stderr or "")).lower()

    with pytest.raises(ValueError, match="dual-axis"):
        validate_compare_axes(
            None,
            None,
            tmp_path / "a.yaml",
            tmp_path / "b.yaml",
            chaos_a="none",
            chaos_b="brownout",
        )


def test_compare_forwards_attach_and_backend_to_test_session(tmp_path: Path) -> None:
    _write_chaos_manifest(tmp_path, include_profiles=True)
    captured_cfgs: list[TestRunConfig] = []

    def fake_session(
        _ws: Path, _cfg: object, run_cfg: TestRunConfig, **_kwargs: object
    ) -> TestRunOutcome:
        captured_cfgs.append(run_cfg)
        return TestRunOutcome(
            exit_code=0,
            domain_id=50,
            cases=[],
            regressions=[],
            budget_breaches=[],
            artifact_dir=run_cfg.output_dir,
            root_cause_card=None,
        )

    with patch("romarionette.core.testing.compare.run_test_session", side_effect=fake_session):
        res = runner.invoke(
            app,
            [
                "compare",
                "--path",
                str(tmp_path),
                "--suite",
                "unit",
                "--chaos-a",
                "none",
                "--chaos-b",
                "brownout",
                "--rounds",
                "1",
                "--attach",
                "--backend",
                "ros2",
                "--output",
                str(tmp_path / "cmp_attach"),
            ],
        )

    assert res.exit_code == 0, res.output
    assert len(captured_cfgs) == 2
    for run_cfg in captured_cfgs:
        assert run_cfg.attach is True
        assert run_cfg.backend == "ros2"


def test_compare_loads_suite_subdir_metrics_and_video_paths(tmp_path: Path) -> None:
    _write_chaos_manifest(tmp_path, include_profiles=True)
    stitched: list[tuple[Path, Path]] = []

    def fake_session(
        _ws: Path, _cfg: object, run_cfg: TestRunConfig, **_kwargs: object
    ) -> TestRunOutcome:
        assert run_cfg.output_dir is not None
        out = run_cfg.output_dir
        out.mkdir(parents=True, exist_ok=True)
        # Outer orchestrator summary has sim_time_s=0.0 and no evidence.mp4.
        (out / "summary.json").write_text(
            json.dumps({"suite": "unit", "passed": True, "sim_time_s": 0.0}),
            encoding="utf-8",
        )
        suite_dir = out / "unit"
        suite_dir.mkdir(parents=True, exist_ok=True)
        is_cand = run_cfg.chaos_profile is not None
        (suite_dir / "summary.json").write_text(
            json.dumps({"suite": "unit", "passed": True, "sim_time_s": 12.0 if is_cand else 10.0}),
            encoding="utf-8",
        )
        (suite_dir / "expectations.json").write_text(
            json.dumps({"summary": {"failed": 0, "invariants_failed": 0}}),
            encoding="utf-8",
        )
        (suite_dir / "steps.json").write_text(
            json.dumps(
                [
                    {
                        "step_idx": 1,
                        "title": "dock",
                        "sim_duration_s": 12.0 if is_cand else 10.0,
                        "passed": True,
                        "expectations_failed": 0,
                    }
                ]
            ),
            encoding="utf-8",
        )
        (suite_dir / "evidence.mp4").write_bytes(b"fake-mp4")
        return TestRunOutcome(
            exit_code=0,
            domain_id=50,
            cases=[],
            regressions=[],
            budget_breaches=[],
            artifact_dir=out,
            root_cause_card=None,
        )

    def fake_stitch(cand_mp4: Path, base_mp4: Path, **_kwargs: object) -> dict[str, object]:
        stitched.append((cand_mp4, base_mp4))
        return {"status": "ok"}

    with (
        patch("romarionette.core.testing.compare.run_test_session", side_effect=fake_session),
        patch("romarionette.core.testing.compare.stitch_comparison_video", side_effect=fake_stitch),
    ):
        res = runner.invoke(
            app,
            [
                "compare",
                "--path",
                str(tmp_path),
                "--suite",
                "unit",
                "--chaos-a",
                "none",
                "--chaos-b",
                "brownout",
                "--rounds",
                "1",
                "--video",
                "--output",
                str(tmp_path / "cmp_subdir"),
            ],
        )

    assert res.exit_code == 3, res.output
    cmp_json = json.loads((tmp_path / "cmp_subdir" / "comparison.json").read_text(encoding="utf-8"))
    assert cmp_json["verdict"] == "REGRESSED"
    sim_metric = next(m for m in cmp_json["metrics"] if m["name"] == "sim_time_s")
    assert sim_metric["base_mean"] == pytest.approx(10.0)
    assert sim_metric["cand_mean"] == pytest.approx(12.0)
    assert len(cmp_json["steps"]) == 1
    assert len(stitched) == 1
    assert stitched[0][0].name == "evidence.mp4"
    assert stitched[0][0].parent.name == "unit"
    assert stitched[0][1].parent.name == "unit"


def test_lookup_workspace_chaos_spec_does_not_leak_model_attrs() -> None:
    from romarionette.core.sim.chaos.agent_chaos import _lookup_workspace_chaos_spec
    from romarionette.core.workspace.schema import ChaosWorkspaceConfig

    class FakeCfg:
        chaos = ChaosWorkspaceConfig()

    with pytest.raises(ValueError, match="Unknown chaos profile"):
        _lookup_workspace_chaos_spec(FakeCfg(), "profiles")
    with pytest.raises(ValueError, match="Unknown chaos profile"):
        _lookup_workspace_chaos_spec(FakeCfg(), "model_dump")
