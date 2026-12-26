"""Tests for ROS 2 parameter YAML, MCU header, and TypeScript client codegen."""

from pathlib import Path

from ruamel.yaml import YAML

from romarionette.core.codegen import (
    compute_config_sha256,
    generate_mcu_header,
    generate_ros_params,
    generate_ts_bindings,
    sync_generated,
)
from romarionette.core.schema import (
    MarionetteConfig,
    ReadinessConfig,
    RobotConfig,
    SimulationConfig,
    SubsystemConfig,
    TargetConfig,
)


def _load_yaml(path: Path) -> dict[str, object]:
    yaml = YAML(typ="safe")
    with path.open("r", encoding="utf-8") as handle:
        loaded = yaml.load(handle)
    assert isinstance(loaded, dict)
    return loaded


def _make_config(
    subsystems: dict[str, SubsystemConfig] | None = None,
    robots: dict[str, RobotConfig] | None = None,
) -> MarionetteConfig:
    return MarionetteConfig(
        version=1,
        project="rover-alpha",
        target=TargetConfig(
            profile="humble-fortress",
            ubuntu="22.04",
            ros_distro="humble",
            gazebo="fortress",
        ),
        simulation=SimulationConfig(
            world_name="mars_yard",
            launch_cmd="ros2 launch rover_sim sim.launch.py",
            seed=123,
        ),
        readiness=ReadinessConfig(
            require_clock=True,
            topics=["/clock", "/odom", "/scan"],
        ),
        subsystems=subsystems or {},
        robots=robots or {},
    )


def test_generate_ros_params_writes_runtime_and_subsystem_files(tmp_path: Path) -> None:
    config = _make_config(
        subsystems={
            "perception": SubsystemConfig(
                packages=["rover_perception", "rover_vision"],
                inputs=["/camera/image_raw"],
                outputs=["/obstacles"],
            ),
            "localization": SubsystemConfig(
                packages=["rover_localization"],
                inputs=["/imu/data", "/wheel_odom"],
                outputs=["/odom"],
            ),
        }
    )
    output_dir = tmp_path / "nested" / "generated"

    written = generate_ros_params(config, output_dir)

    expected = sorted(
        [
            output_dir / "localization_params.yaml",
            output_dir / "marionette_runtime.yaml",
            output_dir / "perception_params.yaml",
        ]
    )
    assert output_dir.is_dir()
    assert written == expected
    assert all(path.is_file() for path in written)

    runtime_data = _load_yaml(output_dir / "marionette_runtime.yaml")
    assert runtime_data == {
        "marionette_runtime": {
            "ros__parameters": {
                "project": "rover-alpha",
                "target_profile": "humble-fortress",
                "ros_distro": "humble",
                "gazebo": "fortress",
                "sim_seed": 123,
                "readiness_topics": ["/clock", "/odom", "/scan"],
                "require_clock": True,
            }
        }
    }

    localization_data = _load_yaml(output_dir / "localization_params.yaml")
    assert localization_data == {
        "localization": {
            "ros__parameters": {
                "inputs": ["/imu/data", "/wheel_odom"],
                "outputs": ["/odom"],
                "packages": ["rover_localization"],
            }
        }
    }

    perception_data = _load_yaml(output_dir / "perception_params.yaml")
    assert perception_data == {
        "perception": {
            "ros__parameters": {
                "inputs": ["/camera/image_raw"],
                "outputs": ["/obstacles"],
                "packages": ["rover_perception", "rover_vision"],
            }
        }
    }


def test_generate_ros_params_handles_empty_subsystems(tmp_path: Path) -> None:
    config = MarionetteConfig(
        version=1,
        project="minimal-bot",
        target=TargetConfig(
            profile="jazzy-harmonic",
            ubuntu="24.04",
            ros_distro="jazzy",
            gazebo="harmonic",
        ),
    )
    output_dir = tmp_path / "out"

    written = generate_ros_params(config, output_dir)

    assert written == [output_dir / "marionette_runtime.yaml"]
    runtime_data = _load_yaml(output_dir / "marionette_runtime.yaml")
    assert runtime_data == {
        "marionette_runtime": {
            "ros__parameters": {
                "project": "minimal-bot",
                "target_profile": "jazzy-harmonic",
                "ros_distro": "jazzy",
                "gazebo": "harmonic",
                "sim_seed": 42,
                "readiness_topics": [],
                "require_clock": True,
            }
        }
    }


def test_sync_generated_writes_into_marionette_generated_dir(tmp_path: Path) -> None:
    config = _make_config(
        subsystems={
            "navigation": SubsystemConfig(
                packages=["rover_nav"],
                inputs=["/odom"],
                outputs=["/cmd_vel"],
            )
        },
        robots={
            "rover_1": RobotConfig(board="jetson-orin-nano"),
        },
    )

    written = sync_generated(config, tmp_path)

    generated_dir = tmp_path / ".marionette" / "generated"
    assert generated_dir.is_dir()
    assert written == sorted(
        [
            generated_dir / "marionette.client.ts",
            generated_dir / "marionette.types.ts",
            generated_dir / "marionette_config.h",
            generated_dir / "marionette_runtime.yaml",
            generated_dir / "marionette_topics.py",
            generated_dir / "navigation_params.yaml",
        ]
    )

    nav_data = _load_yaml(generated_dir / "navigation_params.yaml")
    assert nav_data == {
        "navigation": {
            "ros__parameters": {
                "inputs": ["/odom"],
                "outputs": ["/cmd_vel"],
                "packages": ["rover_nav"],
            }
        }
    }
    assert (generated_dir / "marionette_config.h").is_file()
    assert (generated_dir / "marionette.types.ts").is_file()
    assert (generated_dir / "marionette.client.ts").is_file()


def test_sync_generated_respects_include_flags(tmp_path: Path) -> None:
    config = _make_config(
        subsystems={
            "navigation": SubsystemConfig(
                packages=["rover_nav"],
                inputs=["/odom"],
                outputs=["/cmd_vel"],
            )
        }
    )

    yaml_only_dir = tmp_path / "yaml_only"
    written_yaml_only = sync_generated(config, yaml_only_dir, include_mcu=False, include_ts=False)
    gen_yaml_only = yaml_only_dir / ".marionette" / "generated"
    assert written_yaml_only == sorted(
        [
            gen_yaml_only / "marionette_runtime.yaml",
            gen_yaml_only / "marionette_topics.py",
            gen_yaml_only / "navigation_params.yaml",
        ]
    )

    mcu_only_dir = tmp_path / "mcu_only"
    written_mcu_only = sync_generated(config, mcu_only_dir, include_mcu=True, include_ts=False)
    gen_mcu_only = mcu_only_dir / ".marionette" / "generated"
    assert written_mcu_only == sorted(
        [
            gen_mcu_only / "marionette_config.h",
            gen_mcu_only / "marionette_runtime.yaml",
            gen_mcu_only / "marionette_topics.py",
            gen_mcu_only / "navigation_params.yaml",
        ]
    )

    ts_only_dir = tmp_path / "ts_only"
    written_ts_only = sync_generated(config, ts_only_dir, include_mcu=False, include_ts=True)
    gen_ts_only = ts_only_dir / ".marionette" / "generated"
    assert written_ts_only == sorted(
        [
            gen_ts_only / "marionette.client.ts",
            gen_ts_only / "marionette.types.ts",
            gen_ts_only / "marionette_runtime.yaml",
            gen_ts_only / "marionette_topics.py",
            gen_ts_only / "navigation_params.yaml",
        ]
    )


def test_compute_config_sha256_is_canonical_and_sensitive_to_changes() -> None:
    config_a = _make_config(
        subsystems={
            "perception": SubsystemConfig(packages=["pkg_p"]),
            "localization": SubsystemConfig(packages=["pkg_l"]),
        },
        robots={
            "beta": RobotConfig(board="rpi5"),
            "alpha": RobotConfig(board="orin-nano"),
        },
    )
    config_b = _make_config(
        subsystems={
            "localization": SubsystemConfig(packages=["pkg_l"]),
            "perception": SubsystemConfig(packages=["pkg_p"]),
        },
        robots={
            "alpha": RobotConfig(board="orin-nano"),
            "beta": RobotConfig(board="rpi5"),
        },
    )

    digest_a = compute_config_sha256(config_a)
    digest_b = compute_config_sha256(config_b)

    assert len(digest_a) == 64
    assert all(ch in "0123456789abcdef" for ch in digest_a)
    assert digest_a == digest_b

    config_b.simulation.seed = 456
    assert compute_config_sha256(config_b) != digest_a


def test_generate_mcu_header_emits_expected_macros(tmp_path: Path) -> None:
    config = _make_config(
        subsystems={"nav": SubsystemConfig(packages=["rover_nav"])},
        robots={
            "rover_1": RobotConfig(board="orin-nano"),
            "rover_2": RobotConfig(board="rpi5"),
        },
    )
    expected_sha = compute_config_sha256(config)
    output_dir = tmp_path / "include"

    header_path = generate_mcu_header(config, output_dir)

    assert header_path == output_dir / "marionette_config.h"
    assert header_path.is_file()
    content = header_path.read_text(encoding="utf-8")
    assert content.startswith("#pragma once")
    assert '#define MARIONETTE_PROJECT "rover-alpha"' in content
    assert '#define MARIONETTE_TARGET_PROFILE "humble-fortress"' in content
    assert "#define MARIONETTE_SIM_SEED 123" in content
    assert f'#define MARIONETTE_CONFIG_SHA256 "{expected_sha}"' in content
    assert "#define MARIONETTE_ROBOT_COUNT 2" in content


def test_generate_ts_bindings_emits_types_and_client(tmp_path: Path) -> None:
    config = _make_config(
        subsystems={
            "perception": SubsystemConfig(packages=["rover_vision"]),
            "localization": SubsystemConfig(packages=["rover_loc"]),
        },
        robots={
            "beta": RobotConfig(board="rpi5"),
            "alpha": RobotConfig(board="orin-nano"),
        },
    )
    expected_sha = compute_config_sha256(config)
    output_dir = tmp_path / "ts"

    written = generate_ts_bindings(config, output_dir)

    types_path = output_dir / "marionette.types.ts"
    client_path = output_dir / "marionette.client.ts"
    assert written == sorted([client_path, types_path])
    assert types_path.is_file()
    assert client_path.is_file()

    types_src = types_path.read_text(encoding="utf-8")
    assert 'export type SafetyState = "READ_ONLY" | "LEASED" | "SAFE_IDLE" | "E_STOP";' in types_src
    assert 'export type SubsystemName = "localization" | "perception";' in types_src
    assert 'export type RobotId = "alpha" | "beta";' in types_src
    assert "export interface Pose2D" in types_src
    assert "export interface TelemetrySnapshot" in types_src
    assert "export interface ControlLeaseState" in types_src
    assert expected_sha in types_src

    client_src = client_path.read_text(encoding="utf-8")
    assert "export const DEFAULT_DEADMAN_MS = 200;" in client_src
    assert "export class MarionetteClient" in client_src
    assert "acquireLease(" in client_src
    assert "releaseLease(" in client_src
    assert "heartbeat(" in client_src
    assert "triggerEstop(" in client_src
    assert "resetEstop(" in client_src
    assert "sendCmdVel(" in client_src
    assert 'from "./marionette.types"' in client_src


def test_generate_ts_bindings_handles_empty_subsystems_and_robots(tmp_path: Path) -> None:
    config = _make_config()
    output_dir = tmp_path / "ts_empty"

    generate_ts_bindings(config, output_dir)

    types_src = (output_dir / "marionette.types.ts").read_text(encoding="utf-8")
    assert "export type SubsystemName = never;" in types_src
    assert "export type RobotId = never;" in types_src


def test_generate_ros_params_overwrites_existing_files(tmp_path: Path) -> None:
    output_dir = tmp_path / "generated"
    first = _make_config(
        subsystems={
            "nav": SubsystemConfig(packages=["pkg_a"], inputs=["/in_a"], outputs=["/out_a"])
        }
    )
    generate_ros_params(first, output_dir)

    updated = _make_config(
        subsystems={
            "nav": SubsystemConfig(packages=["pkg_b"], inputs=["/in_b"], outputs=["/out_b"])
        }
    )
    updated.simulation.seed = 999
    generate_ros_params(updated, output_dir)

    runtime_data = _load_yaml(output_dir / "marionette_runtime.yaml")
    assert runtime_data["marionette_runtime"]["ros__parameters"]["sim_seed"] == 999  # type: ignore[index]
    nav_data = _load_yaml(output_dir / "nav_params.yaml")
    assert nav_data == {
        "nav": {
            "ros__parameters": {
                "inputs": ["/in_b"],
                "outputs": ["/out_b"],
                "packages": ["pkg_b"],
            }
        }
    }
