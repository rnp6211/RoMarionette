"""ROS 2 parameter YAML generation for Marionette manifests."""

from pathlib import Path
from typing import Any

from ruamel.yaml import YAML

from romarionette.core.schema import MarionetteConfig


def _create_yaml_emitter() -> YAML:
    yaml = YAML()
    yaml.default_flow_style = False
    yaml.indent(mapping=2, sequence=4, offset=2)
    return yaml


def _write_yaml(yaml: YAML, path: Path, payload: dict[str, Any]) -> Path:
    with path.open("w", encoding="utf-8") as handle:
        yaml.dump(payload, handle)
    return path


def generate_ros_params(config: MarionetteConfig, output_dir: Path) -> list[Path]:
    """Emit ROS 2 ``ros__parameters`` YAML files for runtime and subsystems."""
    output_dir.mkdir(parents=True, exist_ok=True)
    yaml = _create_yaml_emitter()

    runtime_payload: dict[str, Any] = {
        "marionette_runtime": {
            "ros__parameters": {
                "project": config.project,
                "target_profile": config.target.profile,
                "ros_distro": config.target.ros_distro,
                "gazebo": config.target.gazebo,
                "sim_seed": config.simulation.seed,
                "readiness_topics": list(config.readiness.topics),
                "require_clock": config.readiness.require_clock,
            }
        }
    }
    written: list[Path] = [
        _write_yaml(yaml, output_dir / "marionette_runtime.yaml", runtime_payload)
    ]

    for subsystem_name, subsystem in config.subsystems.items():
        subsystem_payload: dict[str, Any] = {
            subsystem_name: {
                "ros__parameters": {
                    "inputs": list(subsystem.inputs),
                    "outputs": list(subsystem.outputs),
                    "packages": list(subsystem.packages),
                }
            }
        }
        written.append(
            _write_yaml(yaml, output_dir / f"{subsystem_name}_params.yaml", subsystem_payload)
        )

    return sorted(written)


def sync_generated(config: MarionetteConfig, workspace_root: Path) -> list[Path]:
    """Generate ROS 2 parameter YAML files into ``<workspace_root>/.marionette/generated``."""
    return generate_ros_params(config, workspace_root / ".marionette" / "generated")


__all__ = ["generate_ros_params", "sync_generated"]
