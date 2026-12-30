"""Unit tests for rootless-default SSH deployer with atomic swap and auto-rollback."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from romarionette.core.hardware.deployer import (
    build_deploy_plan,
    deploy_robots,
    execute_deploy,
)
from romarionette.core.workspace.codegen import sync_generated
from romarionette.core.workspace.schema import MarionetteConfig, RobotConfig, TargetConfig


def _write_pkg(pkg_dir: Path, name: str) -> None:
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "package.xml").write_text(
        f'<?xml version="1.0"?>\n<package format="3"><name>{name}</name></package>\n',
        encoding="utf-8",
    )


def _make_config(tmp_path: Path, *, remote_root: str = "~/marionette") -> MarionetteConfig:
    _write_pkg(tmp_path / "src" / "robot_1" / "pkg_a", "pkg_a")
    _write_pkg(tmp_path / "src" / "robot_2" / "pkg_b", "pkg_b")
    cfg = MarionetteConfig(
        version=1,
        project="deploy_demo",
        target=TargetConfig(
            profile="humble-fortress",
            ubuntu="22.04",
            ros_distro="humble",
            gazebo="fortress",
        ),
        robots={
            "rover_1": RobotConfig(
                board="jetson-orin-nano",
                host="rover@192.168.10.11",
                remote_root=remote_root,
                workspace_bucket="robot_1",
                packages=["pkg_a"],
            ),
            "rover_2": RobotConfig(
                board="rpi5",
                host="pi@192.168.10.12",
                remote_root=remote_root,
                workspace_bucket="robot_2",
                packages=["pkg_b"],
            ),
        },
    )
    sync_generated(cfg, tmp_path)
    return cfg


def test_build_deploy_plan_defaults_to_rootless_home_marionette_and_honors_override(
    tmp_path: Path,
) -> None:
    cfg = _make_config(tmp_path, remote_root="~/marionette")
    plan = build_deploy_plan("rover_1", "rover@192.168.10.11", cfg, workspace_root=tmp_path)
    joined = "\n".join(plan)
    assert "$HOME/marionette/releases/" in joined
    assert "$HOME/marionette/current" in joined
    assert "romarionette doctor --profile hw --robot rover_1" in joined

    opt_cfg = _make_config(tmp_path, remote_root="/opt/marionette")
    opt_plan = build_deploy_plan("rover_1", "rover@192.168.10.11", opt_cfg, workspace_root=tmp_path)
    opt_joined = "\n".join(opt_plan)
    assert "/opt/marionette/releases/" in opt_joined
    assert "/opt/marionette/current" in opt_joined


def test_execute_deploy_runs_all_commands_and_succeeds(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    recorded: list[str] = []

    def fake_runner(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        joined = " ".join(cmd)
        recorded.append(joined)
        if "readlink -f" in joined:
            return subprocess.CompletedProcess(
                cmd, 0, stdout="/home/rover/marionette/releases/prev\n", stderr=""
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="ok\n", stderr="")

    result = execute_deploy(
        "rover_1",
        "rover@192.168.10.11",
        tmp_path / "exports",
        cfg,
        workspace_root=tmp_path,
        dry_run=False,
        cmd_runner=fake_runner,
    )
    assert result.passed is True
    assert result.rolled_back is False
    assert result.previous_release == "/home/rover/marionette/releases/prev"
    assert any("scp " in c for c in recorded)
    assert any("ln -sfn" in c and "mv -Tf" in c for c in recorded)
    assert any("romarionette doctor --profile hw --robot rover_1" in c for c in recorded)


def test_execute_deploy_rolls_back_symlink_when_remote_doctor_fails(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    recorded: list[str] = []

    def fake_runner(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        joined = " ".join(cmd)
        recorded.append(joined)
        if "readlink -f" in joined:
            return subprocess.CompletedProcess(
                cmd, 0, stdout="/home/rover/marionette/releases/prev\n", stderr=""
            )
        if "doctor --profile hw" in joined:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="missing /dev/ttyUSB0")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    result = execute_deploy(
        "rover_1",
        "rover@192.168.10.11",
        tmp_path / "exports",
        cfg,
        workspace_root=tmp_path,
        dry_run=False,
        rollback_on_failure=True,
        cmd_runner=fake_runner,
    )
    assert result.passed is False
    assert result.rolled_back is True
    assert any("ln -sfn /home/rover/marionette/releases/prev" in c for c in recorded)


def test_deploy_robots_deploys_n_robots_and_aggregates_status(tmp_path: Path) -> None:
    cfg = _make_config(tmp_path)
    report = deploy_robots(
        cfg,
        tmp_path / "exports",
        workspace_root=tmp_path,
        dry_run=True,
    )
    assert report.passed is True
    assert sorted(report.robots.keys()) == ["rover_1", "rover_2"]
    assert all(r.dry_run for r in report.robots.values())

    with pytest.raises(ValueError, match="host"):
        build_deploy_plan("rover_1", "   ", cfg, workspace_root=tmp_path)
