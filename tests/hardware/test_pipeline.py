"""Unit tests for continuous Sim->HIL->HW pipeline, offline bundle merge, and physical evidence SVG."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from romarionette.core.hardware.pipeline import run_hardware_pipeline
from romarionette.core.hardware.session import (
    merge_robot_bundles,
    render_physical_evidence_svg,
)
from romarionette.core.workspace.codegen import sync_generated
from romarionette.core.workspace.schema import (
    MarionetteConfig,
    ModelArtifactConfig,
    RobotConfig,
    TargetConfig,
)
from romarionette.core.workspace.skills import sync_agent_skills
from romarionette.core.workspace.workspace import (
    init_workspace,
    patch_agents_md,
    patch_claude_md,
    patch_gitignore,
)


def _write_pkg(pkg_dir: Path, name: str) -> None:
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "package.xml").write_text(
        f'<?xml version="1.0"?>\n<package format="3"><name>{name}</name></package>\n',
        encoding="utf-8",
    )


def _build_pipeline_workspace(tmp_path: Path, *, corrupt_model: bool = False) -> Path:
    init_workspace(tmp_path, role="robot", target_profile="humble-fortress")
    _write_pkg(tmp_path / "src" / "shared" / "common_lib", "common_lib")
    _write_pkg(tmp_path / "src" / "robot_1" / "pkg_a", "pkg_a")
    _write_pkg(tmp_path / "src" / "robot_2" / "pkg_b", "pkg_b")

    model_path = tmp_path / "models" / "det.onnx"
    model_path.parent.mkdir(parents=True, exist_ok=True)
    payload = b"dummy-onnx-weights"
    model_path.write_bytes(payload)
    sha = "0" * 64 if corrupt_model else hashlib.sha256(payload).hexdigest()

    cfg = MarionetteConfig(
        version=1,
        project="pipeline_demo",
        target=TargetConfig(
            profile="humble-fortress",
            ubuntu="22.04",
            ros_distro="humble",
            gazebo="fortress",
        ),
        models={"det": ModelArtifactConfig(path="models/det.onnx", sha256=sha)},
        robots={
            "rover_alpha": RobotConfig(
                board="jetson-orin-nano",
                host="rover@192.168.10.11",
                workspace_bucket="robot_1",
                packages=["pkg_a"],
                models=["det"],
            ),
            "rover_beta": RobotConfig(
                board="rpi5",
                host="pi@192.168.10.12",
                workspace_bucket="robot_2",
                packages=["pkg_b"],
            ),
        },
    )
    from ruamel.yaml import YAML

    yaml = YAML()
    with (tmp_path / "marionette.yaml").open("w", encoding="utf-8") as handle:
        yaml.dump(cfg.model_dump(mode="json"), handle)
    patch_gitignore(tmp_path)
    patch_agents_md(tmp_path, "humble-fortress")
    patch_claude_md(tmp_path)
    sync_agent_skills(tmp_path)
    sync_generated(cfg, tmp_path)
    return tmp_path


def test_merge_robot_bundles_aggregates_offline_robots_and_renders_freespace_svg(
    tmp_path: Path,
) -> None:
    r1 = tmp_path / "bundle_alpha"
    r1.mkdir()
    (r1 / "summary.json").write_text(
        json.dumps({"suite": "hw:rover_alpha", "passed": True}), encoding="utf-8"
    )
    (r1 / "diagnosis.json").write_text(
        json.dumps({"status": "PASSED", "categories": ["HEALTHY"]}), encoding="utf-8"
    )
    (r1 / "forensics.json").write_text(
        json.dumps(
            {
                "rover_alpha": {
                    "pose_history": [
                        {"t": 0.0, "x": 0.0, "y": 0.0, "yaw": 0.0},
                        {"t": 1.0, "x": 1.5, "y": 0.4, "yaw": 0.2},
                    ]
                }
            }
        ),
        encoding="utf-8",
    )

    r2 = tmp_path / "bundle_beta"
    r2.mkdir()
    (r2 / "summary.json").write_text(
        json.dumps({"suite": "hw:rover_beta", "passed": False}), encoding="utf-8"
    )
    (r2 / "diagnosis.json").write_text(
        json.dumps(
            {
                "status": "FAILED",
                "categories": ["HIL_DEADLINE_MISSED"],
                "failure_reason": "Missed 2 deadlines",
            }
        ),
        encoding="utf-8",
    )
    (r2 / "forensics.json").write_text(
        json.dumps(
            {
                "rover_beta": {
                    "pose_history": [
                        {"t": 0.0, "x": 0.0, "y": -0.5, "yaw": 0.0},
                        {"t": 1.0, "x": 0.8, "y": -0.8, "yaw": -0.1},
                    ]
                }
            }
        ),
        encoding="utf-8",
    )

    out_dir = tmp_path / "merged"
    report = merge_robot_bundles([r1, r2], out_dir, project="demo")
    assert report.mode == "offline_merge"
    assert report.passed is False
    assert (out_dir / "hw_debug_report.json").is_file()
    assert (out_dir / "hw_debug_report.html").is_file()
    svg_path = out_dir / "hw_evidence_sheet.svg"
    assert svg_path.is_file()
    svg_text = svg_path.read_text(encoding="utf-8")
    assert "PHYSICAL ODOM/TF" in svg_text
    assert "NO ARENA OVERLAY" in svg_text


def test_render_physical_evidence_svg_uses_recorded_map_or_explicit_arena_sdf(
    tmp_path: Path,
) -> None:
    poses = {
        "rover_alpha": [
            {"t": 0.0, "x": 0.0, "y": 0.0, "yaw": 0.0},
            {"t": 1.0, "x": 1.0, "y": 1.0, "yaw": 0.0},
        ]
    }
    svg_map = render_physical_evidence_svg(
        poses,
        tmp_path / "recorded.svg",
        recorded_map={"points": [(0.5, 0.5), (1.2, 0.2)]},
    )
    map_text = svg_map.read_text(encoding="utf-8")
    assert "RECORDED MAP" in map_text

    sdf = tmp_path / "arena.sdf"
    sdf.write_text(
        """<sdf version="1.7"><world name="arena">
  <model name="wall_n"><static>true</static><pose>0 2 0.5 0 0 0</pose>
    <link name="l"><collision name="c"><geometry><box><size>4 0.2 1</size></box></geometry></collision></link>
  </model>
</world></sdf>""",
        encoding="utf-8",
    )
    svg_sdf = render_physical_evidence_svg(poses, tmp_path / "sdf.svg", arena_sdf=sdf)
    sdf_text = svg_sdf.read_text(encoding="utf-8")
    assert "SDF REFERENCE" in sdf_text


def test_run_hardware_pipeline_executes_stages_and_emits_unified_report(tmp_path: Path) -> None:
    ws = _build_pipeline_workspace(tmp_path)
    out = tmp_path / "pipeline_out"
    report = run_hardware_pipeline(
        ws,
        stages=("preflight", "export", "deploy"),
        export_fmt="bundle",
        execute_deploy=False,
        output_dir=out,
    )
    assert report.passed is True
    assert [s.stage for s in report.stages] == ["preflight", "export", "deploy"]
    assert all(s.status == "passed" for s in report.stages)
    assert (out / "pipeline_report.json").is_file()
    assert (out / "pipeline_report.html").is_file()
    assert (out / "exports" / "export-manifest.json").is_file()


def test_run_hardware_pipeline_stops_at_failed_export_gate(tmp_path: Path) -> None:
    ws = _build_pipeline_workspace(tmp_path, corrupt_model=True)
    out = tmp_path / "pipeline_fail"
    report = run_hardware_pipeline(
        ws,
        stages=("preflight", "export", "deploy"),
        export_fmt="bundle",
        execute_deploy=False,
        output_dir=out,
    )
    assert report.passed is False
    statuses = {s.stage: s.status for s in report.stages}
    assert statuses["export"] == "failed"
    assert statuses["deploy"] == "skipped"


def test_find_manifest_world_shapes_skips_build_install_and_log(
    tmp_path: Path,
    monkeypatch: object,
) -> None:
    from romarionette.pytest_plugin.plugin import _find_manifest_world_shapes

    sdf_body = (
        '<sdf version="1.7"><world name="warehouse_arena">'
        '<model name="wall"><static>true</static><pose>0 0 0 0 0 0</pose>'
        "<link name='l'><collision name='c'><geometry><box><size>1 1 1</size></box>"
        "</geometry></collision></link></model></world></sdf>"
    )
    bad_build_sdf = tmp_path / "build" / "warehouse_sim" / "worlds" / "warehouse_arena.sdf"
    bad_build_sdf.parent.mkdir(parents=True)
    bad_build_sdf.write_text(sdf_body, encoding="utf-8")
    good_src_sdf = tmp_path / "src" / "sim" / "warehouse_sim" / "worlds" / "warehouse_arena.sdf"
    good_src_sdf.parent.mkdir(parents=True)
    good_src_sdf.write_text(sdf_body, encoding="utf-8")

    manifest_path = tmp_path / "marionette.yaml"
    manifest = MarionetteConfig(
        version=1,
        project="sdf_skip_demo",
        target=TargetConfig(
            profile="humble-fortress",
            ubuntu="22.04",
            ros_distro="humble",
            gazebo="fortress",
        ),
        simulation={"world_name": "warehouse_arena"},
    )

    from romarionette.pytest_plugin import plugin as plugin_mod

    real_loader = plugin_mod.load_sdf_map_geometry

    def _guard_loader(path: Path) -> list[object]:
        if "build" in path.parts:
            raise OSError(f"Simulated unreadable Linux symlink in build/: {path}")
        return real_loader(path)

    monkeypatch.setattr(plugin_mod, "load_sdf_map_geometry", _guard_loader)  # type: ignore[attr-defined]
    shapes = _find_manifest_world_shapes(manifest, manifest_path)
    assert len(shapes) == 1
