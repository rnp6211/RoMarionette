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


def test_doctor_hw_scoped_to_single_robot_ignores_other_boards_devices(tmp_path: Path) -> None:
    init_workspace(tmp_path, role="robot", target_profile="humble-fortress")
    (tmp_path / "marionette.yaml").write_text(
        """version: 1
project: multi_hw_demo
target:
  profile: humble-fortress
  ubuntu: "22.04"
  ros_distro: humble
  gazebo: fortress
robots:
  rover_alpha:
    board: jetson-orin-nano
    devices:
      - {path: "/dev/ttyUSB0", symlink: "/dev/marionette_alpha", latency_ms: 1}
  rover_beta:
    board: raspberry-pi-5
    devices:
      - {path: "/dev/ttyACM0", symlink: "/dev/marionette_beta", latency_ms: 1}
""",
        encoding="utf-8",
    )
    dev_root = tmp_path / "dev"
    dev_root.mkdir()
    (dev_root / "marionette_alpha").write_text("", encoding="utf-8")

    def fake_cmd(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 0, stdout="Leap status     : Normal\n", stderr="")

    alpha_checks = {
        c.name: c
        for c in run_doctor(
            tmp_path,
            profile="hw",
            robot_id="rover_alpha",
            dev_root=dev_root,
            sysfs_root=tmp_path / "sysfs",
            cmd_runner=fake_cmd,
        )
    }
    beta_checks = {
        c.name: c
        for c in run_doctor(
            tmp_path,
            profile="hw",
            robot_id="rover_beta",
            dev_root=dev_root,
            sysfs_root=tmp_path / "sysfs",
            cmd_runner=fake_cmd,
        )
    }
    assert alpha_checks["hw_devices"].ok is True
    assert beta_checks["hw_devices"].ok is False
    assert "marionette_beta" in beta_checks["hw_devices"].detail


def test_doctor_hw_verifies_robot_model_sha256_and_dds_peers(tmp_path: Path) -> None:
    import hashlib

    model_file = tmp_path / "models" / "det.onnx"
    model_file.parent.mkdir(parents=True)
    payload = b"onnx-weights"
    model_file.write_bytes(payload)
    good_sha = hashlib.sha256(payload).hexdigest()

    init_workspace(tmp_path, role="robot", target_profile="humble-fortress")
    (tmp_path / "marionette.yaml").write_text(
        f"""version: 1
project: hw_model_dds
target:
  profile: humble-fortress
  ubuntu: "22.04"
  ros_distro: humble
  gazebo: fortress
models:
  det:
    path: "models/det.onnx"
    sha256: "{good_sha}"
robots:
  rover_alpha:
    board: jetson-orin-nano
    models: ["det"]
    dds:
      mode: unicast_peers
      rmw: cyclonedds
      domain_id: 42
      peers: ["192.0.2.1"]
""",
        encoding="utf-8",
    )

    def fake_cmd(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 0, stdout="Leap status     : Normal\n", stderr="")

    ok_checks = {
        c.name: c
        for c in run_doctor(
            tmp_path,
            profile="hw",
            robot_id="rover_alpha",
            dev_root=tmp_path / "dev",
            sysfs_root=tmp_path / "sysfs",
            cmd_runner=fake_cmd,
        )
    }
    assert ok_checks["hw_models_sha256"].ok is True
    assert "hw_dds_peers" in ok_checks

    model_file.write_bytes(b"corrupted-weights")
    bad_checks = {
        c.name: c
        for c in run_doctor(
            tmp_path,
            profile="hw",
            robot_id="rover_alpha",
            dev_root=tmp_path / "dev",
            sysfs_root=tmp_path / "sysfs",
            cmd_runner=fake_cmd,
        )
    }
    assert bad_checks["hw_models_sha256"].ok is False
    assert "det" in bad_checks["hw_models_sha256"].detail
