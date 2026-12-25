"""Tests for ROS 2 parameter YAML codegen."""

from pathlib import Path

from ruamel.yaml import YAML

from romarionette.core.codegen import generate_ros_params, sync_generated
from romarionette.core.schema import (
    MarionetteConfig,
    ReadinessConfig,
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


def _make_config(subsystems: dict[str, SubsystemConfig] | None = None) -> MarionetteConfig:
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
        }
    )

    written = sync_generated(config, tmp_path)

    generated_dir = tmp_path / ".marionette" / "generated"
    assert generated_dir.is_dir()
    assert written == sorted(
        [
            generated_dir / "marionette_runtime.yaml",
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
