"""Tests for Marionette manifest schemas and priority parsing."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from romarionette.core import (
    DEFAULT_PRIORITY,
    PRIORITY_ALIASES,
    ClientEndpointsConfig,
    ContractSpec,
    MarionetteClientConfig,
    MarionetteConfig,
    TargetConfig,
    load_client_config,
    load_workspace_config,
    parse_priority,
)


def test_parse_priority_aliases_and_integers() -> None:
    assert DEFAULT_PRIORITY == 100
    assert PRIORITY_ALIASES == {"P0": 0, "P1": 10, "P2": 50, "P3": 100}

    assert parse_priority("P0") == 0
    assert parse_priority("p1") == 10
    assert parse_priority("  p2 ") == 50
    assert parse_priority("P3") == 100

    assert parse_priority(0) == 0
    assert parse_priority(1) == 1
    assert parse_priority(25) == 25
    assert parse_priority(100) == 100
    assert parse_priority(999) == 999


@pytest.mark.parametrize("bad_value", [-1, -100, "P4", "high", "", True, False])
def test_invalid_priority_rejected(bad_value: int | str | bool) -> None:
    with pytest.raises(ValueError):
        parse_priority(bad_value)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        ContractSpec(id="c1", required_tier=1, priority=bad_value)  # type: ignore[arg-type]


def test_valid_workspace_manifest_roundtrip(tmp_path: Path) -> None:
    manifest_yaml = """
version: 1
project: rover-alpha
target:
  profile: humble-fortress
  ubuntu: "22.04"
  ros_distro: humble
  gazebo: fortress
simulation:
  world_name: mars_yard
  launch_cmd: "ros2 launch rover_sim sim.launch.py"
  headless_args: ["-s", "--headless-rendering"]
  seed: 123
readiness:
  require_clock: true
  topics: ["/clock", "/odom"]
  tf_frames: [["map", "odom"], ["odom", "base_link"]]
  sim_timeout_s: 30.0
subsystems:
  localization:
    packages: ["rover_localization"]
    launch_cmd: "ros2 launch rover_localization ekf.launch.py"
    inputs: ["/imu/data"]
    outputs: ["/odom"]
    contracts:
      - id: loc.odom_continuity
        required_tier: 1
        priority: P0
      - id: loc.ekf_covariance
        required_tier: 2
        priority: 25
      - id: loc.default_prio
        required_tier: "unit"
test_suites:
  smoke:
    runner: pytest
    packages: ["rover_tests"]
    priority: "p1"
  full_sim:
    runner: colcon
    cmd: "colcon test"
    profile: headless
    priority: P3
models:
  detector:
    path: models/detector.onnx
    sha256: deadbeef
    runtime: onnxruntime
    input_size: [1, 3, 640, 640]
    classes:
      0: rock
      1: crater
performance_budgets:
  min_rtf: 0.8
  max_rss_growth_mb_per_min: 5.0
  max_idle_cpu_pct: 15.0
  nodes:
    ekf_node:
      max_rss_mb: 256.0
      p95_latency_ms: 12.5
      min_hz: 50.0
audit:
  forbidden_imports:
    rover_nav: ["gazebo_msgs"]
  forbid_sim_deps_in: ["rover_nav"]
  forbid_wall_timers: true
  require_gated_debug_pubs: true
robots:
  rover_1:
    board: jetson-orin
    arch: arm64
    ros_base: ros-humble-ros-base
    packages: ["rover_nav"]
    exclude: ["rover_sim"]
    devices:
      - path: /dev/ttyUSB0
        symlink: /dev/lidar
        latency_ms: 1
    gpu: nvidia
    calibration: calib/rover_1.yaml
    agent_port: 8081
"""
    manifest_path = tmp_path / "marionette.yaml"
    manifest_path.write_text(manifest_yaml, encoding="utf-8")

    cfg = load_workspace_config(manifest_path)
    assert isinstance(cfg, MarionetteConfig)
    assert cfg.version == 1
    assert cfg.project == "rover-alpha"
    assert cfg.target == TargetConfig(
        profile="humble-fortress",
        ubuntu="22.04",
        ros_distro="humble",
        gazebo="fortress",
    )
    assert cfg.simulation.seed == 123
    assert cfg.readiness.tf_frames == [["map", "odom"], ["odom", "base_link"]]

    contracts = cfg.subsystems["localization"].contracts
    assert [c.id for c in contracts] == [
        "loc.odom_continuity",
        "loc.ekf_covariance",
        "loc.default_prio",
    ]
    assert [c.priority for c in contracts] == [0, 25, 100]
    ordered = sorted(contracts, key=lambda c: c.priority)
    assert [c.id for c in ordered] == [
        "loc.odom_continuity",
        "loc.ekf_covariance",
        "loc.default_prio",
    ]

    assert cfg.test_suites["smoke"].priority == 10
    assert cfg.test_suites["full_sim"].priority == 100
    assert cfg.models["detector"].classes == {0: "rock", 1: "crater"}
    assert cfg.performance_budgets.nodes["ekf_node"].min_hz == 50.0
    assert cfg.robots["rover_1"].devices[0].symlink == "/dev/lidar"

    # Model roundtrip
    dumped = cfg.model_dump()
    reloaded = MarionetteConfig.model_validate(dumped)
    assert reloaded == cfg


def test_valid_client_manifest(tmp_path: Path) -> None:
    client_yaml = """
version: 1
role: client
contract_source: ../rover/marionette.yaml
generated_dir: src/generated
dist_dir: dist
default_endpoints:
  sim: ["ws://localhost:8765"]
  field: ["ws://192.168.1.10:8081"]
"""
    client_path = tmp_path / "marionette-client.yaml"
    client_path.write_text(client_yaml, encoding="utf-8")

    cfg = load_client_config(client_path)
    assert isinstance(cfg, MarionetteClientConfig)
    assert cfg.version == 1
    assert cfg.role == "client"
    assert cfg.contract_source == "../rover/marionette.yaml"
    assert cfg.default_endpoints == ClientEndpointsConfig(
        sim=["ws://localhost:8765"],
        field=["ws://192.168.1.10:8081"],
    )


def test_unknown_keys_rejected(tmp_path: Path) -> None:
    manifest_yaml = """
version: 1
project: rover-alpha
target:
  profile: humble-fortress
  ubuntu: "22.04"
  ros_distro: humble
  gazebo: fortress
unexpected_root_key: true
"""
    manifest_path = tmp_path / "marionette.yaml"
    manifest_path.write_text(manifest_yaml, encoding="utf-8")

    with pytest.raises(ValidationError):
        load_workspace_config(manifest_path)

    with pytest.raises(ValidationError):
        ContractSpec(id="c1", required_tier="unit", extra_field="nope")  # type: ignore[call-arg]

    client_yaml = """
version: 1
role: client
contract_source: ../rover/marionette.yaml
unknown_client_key: 123
"""
    client_path = tmp_path / "marionette-client.yaml"
    client_path.write_text(client_yaml, encoding="utf-8")
    with pytest.raises(ValidationError):
        load_client_config(client_path)


def test_invalid_target_profile_and_version_rejected() -> None:
    with pytest.raises(ValidationError):
        TargetConfig(
            profile="galactic-ignition",  # type: ignore[arg-type]
            ubuntu="20.04",
            ros_distro="galactic",
            gazebo="ignition",
        )

    with pytest.raises(ValidationError):
        MarionetteConfig(
            version=2,  # type: ignore[arg-type]
            project="rover",
            target=TargetConfig(
                profile="humble-fortress",
                ubuntu="22.04",
                ros_distro="humble",
                gazebo="fortress",
            ),
        )

    with pytest.raises(ValidationError):
        MarionetteClientConfig(
            version=2,  # type: ignore[arg-type]
            role="client",
            contract_source="marionette.yaml",
        )


@pytest.mark.parametrize("raw_content", ["", "   \n", "- a\n- b\n"])
def test_empty_and_non_mapping_yaml_raises_value_error(tmp_path: Path, raw_content: str) -> None:
    ws_path = tmp_path / "marionette.yaml"
    ws_path.write_text(raw_content, encoding="utf-8")
    with pytest.raises(ValueError, match="Expected YAML mapping"):
        load_workspace_config(ws_path)

    client_path = tmp_path / "marionette-client.yaml"
    client_path.write_text(raw_content, encoding="utf-8")
    with pytest.raises(ValueError, match="Expected YAML mapping"):
        load_client_config(client_path)


def test_testing_config_defaults_and_overrides(tmp_path: Path) -> None:
    minimal_yaml = """
version: 1
project: rover-alpha
target:
  profile: humble-fortress
  ubuntu: "22.04"
  ros_distro: humble
  gazebo: fortress
"""
    manifest_path = tmp_path / "marionette.yaml"
    manifest_path.write_text(minimal_yaml, encoding="utf-8")
    cfg = load_workspace_config(manifest_path)

    assert cfg.testing.require_expectations == "warn"
    assert cfg.testing.evidence_max_tiles == 16
    assert cfg.testing.invariants.enabled is True
    assert cfg.testing.invariants.clock_advancing is True
    assert cfg.testing.invariants.no_fatal_ros_logs is True
    assert cfg.testing.invariants.bringup_grace_sim_s == 3.0
    assert cfg.testing.invariants.min_rtf is None
    assert cfg.testing.invariants.max_pose_jump_m is None

    custom_yaml = """
version: 1
project: rover-alpha
target:
  profile: humble-fortress
  ubuntu: "22.04"
  ros_distro: humble
  gazebo: fortress
testing:
  require_expectations: error
  evidence_max_tiles: 12
  invariants:
    enabled: true
    clock_advancing: true
    no_fatal_ros_logs: true
    bringup_grace_sim_s: 2.5
    min_rtf: 0.4
    max_pose_jump_m: 1.5
"""
    manifest_path.write_text(custom_yaml, encoding="utf-8")
    custom_cfg = load_workspace_config(manifest_path)
    assert custom_cfg.testing.require_expectations == "error"
    assert custom_cfg.testing.evidence_max_tiles == 12
    assert custom_cfg.testing.invariants.bringup_grace_sim_s == 2.5
    assert custom_cfg.testing.invariants.min_rtf == 0.4
    assert custom_cfg.testing.invariants.max_pose_jump_m == 1.5


@pytest.mark.parametrize(
    "bad_testing",
    [
        {"require_expectations": "strict"},
        {"evidence_max_tiles": 0},
        {"invariants": {"bringup_grace_sim_s": -1.0}},
        {"invariants": {"unknown_key": True}},
        {"invariants": {"min_rtf": -0.1}},
        {"invariants": {"max_pose_jump_m": 0.0}},
    ],
)
def test_testing_config_validation_errors(bad_testing: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        MarionetteConfig(
            version=1,
            project="rover",
            target=TargetConfig(
                profile="humble-fortress",
                ubuntu="22.04",
                ros_distro="humble",
                gazebo="fortress",
            ),
            testing=bad_testing,  # type: ignore[arg-type]
        )
