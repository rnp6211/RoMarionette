"""CLI tests for romarionette compare and render commands."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from typer.testing import CliRunner

from romarionette.cli.main import app

runner = CliRunner()


def test_cli_compare_offline_bundles_pass_and_regressed(tmp_path: Path) -> None:
    base_dir = tmp_path / "base"
    cand_ok = tmp_path / "cand_ok"
    cand_bad = tmp_path / "cand_bad"
    for d in (base_dir, cand_ok, cand_bad):
        d.mkdir()

    (base_dir / "summary.json").write_text(
        json.dumps({"suite": "s", "passed": True, "sim_time_s": 5.0}), encoding="utf-8"
    )
    (cand_ok / "summary.json").write_text(
        json.dumps({"suite": "s", "passed": True, "sim_time_s": 5.1}), encoding="utf-8"
    )
    (cand_bad / "summary.json").write_text(
        json.dumps({"suite": "s", "passed": True, "sim_time_s": 7.0}), encoding="utf-8"
    )
    (base_dir / "expectations.json").write_text(
        json.dumps({"summary": {"failed": 0}}), encoding="utf-8"
    )
    (cand_bad / "expectations.json").write_text(
        json.dumps({"summary": {"failed": 1}}), encoding="utf-8"
    )

    out_ok = tmp_path / "out_ok"
    res_ok = runner.invoke(
        app,
        [
            "compare",
            "--base-dir",
            str(base_dir),
            "--cand-dir",
            str(cand_ok),
            "--output",
            str(out_ok),
        ],
    )
    assert res_ok.exit_code == 0
    assert (out_ok / "comparison.json").is_file()
    assert (out_ok / "comparison.html").is_file()

    out_bad = tmp_path / "out_bad"
    res_bad = runner.invoke(
        app,
        [
            "compare",
            "--base-dir",
            str(base_dir),
            "--cand-dir",
            str(cand_bad),
            "--output",
            str(out_bad),
        ],
    )
    assert res_bad.exit_code == 3
    assert "REGRESSED" in res_bad.output


def test_cli_compare_rejects_dual_axis(tmp_path: Path) -> None:
    manifest = tmp_path / "marionette.yaml"
    manifest.write_text(
        "version: 1\nproject: demo\ntarget:\n  profile: humble-fortress\n  ubuntu: '22.04'\n  ros_distro: humble\n  gazebo: fortress\n",
        encoding="utf-8",
    )
    res = runner.invoke(
        app,
        [
            "compare",
            "--path",
            str(tmp_path),
            "--base-ref",
            "main",
            "--cand-ref",
            "HEAD",
            "--base-config",
            str(tmp_path / "a.yaml"),
            "--cand-config",
            str(tmp_path / "b.yaml"),
        ],
    )
    assert res.exit_code == 2
    assert "dual-axis" in res.output.lower() or "dual-axis" in (res.stderr or "").lower()


def test_cli_render_skips_honestly_without_media(tmp_path: Path) -> None:
    raw = tmp_path / "raw_frames"
    raw.mkdir()
    (raw / "frames_meta.json").write_text(
        json.dumps({"frames": [{"frame_idx": 0, "sim_time_s": 1.0, "hud": {}}], "map_shapes": []}),
        encoding="utf-8",
    )
    with (
        patch("romarionette.core.artifacts.evidence.video._has_pillow", return_value=False),
        patch("romarionette.core.artifacts.evidence.video.shutil.which", return_value=None),
    ):
        res = runner.invoke(app, ["render", str(tmp_path), "--format", "all"])
    assert res.exit_code == 0
    assert "skipped" in res.output.lower()
