"""End-to-end dogfood test over a realistic bucketed multi-robot ROS 2 workspace."""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from romarionette.cli.main import app
from romarionette.core.workspace.codegen import check_generated_freshness
from romarionette.core.workspace.schema import load_workspace_config
from romarionette.core.workspace.workspace import (
    detect_launch_files,
    detect_ros_packages,
    detect_world_files,
)

runner = CliRunner()


def _create_package(pkg_dir: Path, name: str, *, dep: str | None = None) -> None:
    pkg_dir.mkdir(parents=True, exist_ok=True)
    dep_xml = f"<depend>{dep}</depend>" if dep else ""
    (pkg_dir / "package.xml").write_text(
        f"<package format='3'><name>{name}</name>{dep_xml}</package>\n",
        encoding="utf-8",
    )


def test_four_bucket_workspace_end_to_end_loop(tmp_path: Path) -> None:
    _create_package(tmp_path / "src" / "shared" / "common_utils", "common_utils")
    _create_package(tmp_path / "src" / "robot_1" / "robot_1_vision", "robot_1_vision")
    _create_package(tmp_path / "src" / "sim" / "arena_sim", "arena_sim", dep="ros_gz_sim")

    world_file = tmp_path / "src" / "sim" / "arena_sim" / "worlds" / "arena.sdf"
    world_file.parent.mkdir(parents=True, exist_ok=True)
    world_file.write_text("<sdf version='1.8'><world name='arena'/></sdf>\n", encoding="utf-8")

    launch_file = tmp_path / "src" / "sim" / "arena_sim" / "launch" / "sim.launch.py"
    launch_file.parent.mkdir(parents=True, exist_ok=True)
    launch_file.write_text("def generate_launch_description():\n    pass\n", encoding="utf-8")

    assert detect_ros_packages(tmp_path) == ["arena_sim", "common_utils", "robot_1_vision"]
    assert [p.name for p in detect_world_files(tmp_path)] == ["arena.sdf"]
    assert [p.name for p in detect_launch_files(tmp_path)] == ["sim.launch.py"]

    res_init = runner.invoke(app, ["init", "--path", str(tmp_path)])
    assert res_init.exit_code == 0, res_init.stdout

    cfg = load_workspace_config(tmp_path / "marionette.yaml")
    assert cfg.simulation.world_name == "arena"
    assert cfg.test_suites["unit"].packages == ["arena_sim", "common_utils", "robot_1_vision"]

    res_ready = runner.invoke(app, ["ready", "--ci", "--path", str(tmp_path)])
    assert res_ready.exit_code == 0, res_ready.stdout
    assert check_generated_freshness(cfg, tmp_path) is True

    res_audit = runner.invoke(app, ["audit", "--path", str(tmp_path)])
    assert res_audit.exit_code == 0, res_audit.stdout

    res_cov = runner.invoke(app, ["coverage", "--path", str(tmp_path)])
    assert res_cov.exit_code == 0, res_cov.stdout

    res_test = runner.invoke(app, ["test", "--dry-run", "--path", str(tmp_path)])
    assert res_test.exit_code == 0, res_test.stdout
