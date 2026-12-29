"""Unit tests for real hardware probes in `doctor --profile hw`."""

from __future__ import annotations

import subprocess
from pathlib import Path

from romarionette.core.workspace.workspace import init_workspace, run_doctor


def _write_hw_manifest(ws: Path) -> None:
    init_workspace(ws, role="robot", target_profile="humble-fortress")
    (ws / "marionette.yaml").write_text(
        """version: 1
project: hw_demo
target:
  profile: humble-fortress
  ubuntu: "22.04"
  ros_distro: humble
  gazebo: fortress
robots:
  rover_1:
    board: jetson-orin-nano
    devices:
      - {path: "/dev/ttyUSB0", symlink: "/dev/marionette_mcu", latency_ms: 1}
      - {path: "/dev/video0"}
""",
        encoding="utf-8",
    )


def test_doctor_sim_profile_skips_hardware_probes(tmp_path: Path) -> None:
    _write_hw_manifest(tmp_path)
    checks = run_doctor(tmp_path, profile="sim")
    names = {c.name for c in checks}
    assert "hw_devices" not in names
    assert "hw_chrony" not in names


def test_doctor_hw_profile_passes_when_all_probes_healthy(tmp_path: Path) -> None:
    _write_hw_manifest(tmp_path)
    dev_root = tmp_path / "dev"
    dev_root.mkdir()
    (dev_root / "marionette_mcu").write_text("", encoding="utf-8")
    (dev_root / "video0").write_text("", encoding="utf-8")
    sysfs_root = tmp_path / "sysfs"
    tty_dir = sysfs_root / "ttyUSB0"
    tty_dir.mkdir(parents=True)
    (tty_dir / "latency_timer").write_text("1\n", encoding="utf-8")

    def fake_cmd(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 0, stdout="Leap status     : Normal\n", stderr="")

    checks = {
        c.name: c
        for c in run_doctor(
            tmp_path,
            profile="hw",
            dev_root=dev_root,
            sysfs_root=sysfs_root,
            cmd_runner=fake_cmd,
        )
    }
    assert checks["hw_devices"].ok is True
    assert checks["hw_video_devices"].ok is True
    assert checks["hw_latency_timer"].ok is True
    assert checks["hw_chrony"].ok is True


def test_doctor_hw_profile_flags_missing_devices_high_latency_and_unsynced_clock(
    tmp_path: Path,
) -> None:
    _write_hw_manifest(tmp_path)
    dev_root = tmp_path / "dev"
    dev_root.mkdir()
    sysfs_root = tmp_path / "sysfs"
    tty_dir = sysfs_root / "ttyUSB0"
    tty_dir.mkdir(parents=True)
    (tty_dir / "latency_timer").write_text("16\n", encoding="utf-8")

    def fake_cmd(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            cmd, 0, stdout="Leap status     : Not synchronised\n", stderr=""
        )

    checks = {
        c.name: c
        for c in run_doctor(
            tmp_path,
            profile="hw",
            dev_root=dev_root,
            sysfs_root=sysfs_root,
            cmd_runner=fake_cmd,
        )
    }
    assert checks["hw_devices"].ok is False
    assert "udevadm" in checks["hw_devices"].detail
    assert checks["hw_video_devices"].ok is False
    assert checks["hw_latency_timer"].ok is False
    assert "16" in checks["hw_latency_timer"].detail
    assert checks["hw_chrony"].ok is False
