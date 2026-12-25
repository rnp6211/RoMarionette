"""ROS 2 parameter YAML, MCU header, and TypeScript client codegen for Marionette."""

import hashlib
import json
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader
from ruamel.yaml import YAML

from romarionette.core.schema import MarionetteConfig

TEMPLATES_DIR: Path = Path(__file__).resolve().parent.parent / "assets" / "templates"


def _create_yaml_emitter() -> YAML:
    yaml = YAML()
    yaml.default_flow_style = False
    yaml.indent(mapping=2, sequence=4, offset=2)
    return yaml


def _write_yaml(yaml: YAML, path: Path, payload: dict[str, Any]) -> Path:
    with path.open("w", encoding="utf-8") as handle:
        yaml.dump(payload, handle)
    return path


def _create_template_env() -> Environment:
    """Create the Jinja2 environment backed by bundled codegen templates."""
    return Environment(
        loader=FileSystemLoader(TEMPLATES_DIR),
        autoescape=False,
        keep_trailing_newline=True,
        trim_blocks=True,
        lstrip_blocks=True,
    )


def compute_config_sha256(config: MarionetteConfig) -> str:
    """Compute a deterministic SHA-256 hex digest from canonical JSON of ``config``."""
    payload = config.model_dump(mode="json")
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _build_template_context(config: MarionetteConfig) -> dict[str, Any]:
    """Build shared Jinja2 rendering context for MCU and TypeScript templates."""
    config_sha256 = compute_config_sha256(config)
    return {
        "project_literal": json.dumps(config.project),
        "target_profile_literal": json.dumps(config.target.profile),
        "ros_distro_literal": json.dumps(config.target.ros_distro),
        "gazebo_literal": json.dumps(config.target.gazebo),
        "sim_seed": config.simulation.seed,
        "config_sha256": config_sha256,
        "config_sha256_literal": json.dumps(config_sha256),
        "robot_count": len(config.robots),
        "subsystem_count": len(config.subsystems),
        "subsystem_literals": [json.dumps(name) for name in sorted(config.subsystems)],
        "robot_literals": [json.dumps(robot_id) for robot_id in sorted(config.robots)],
    }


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


def generate_mcu_header(config: MarionetteConfig, output_dir: Path) -> Path:
    """Emit ``marionette_config.h`` C/C++ configuration header into ``output_dir``."""
    output_dir.mkdir(parents=True, exist_ok=True)
    env = _create_template_env()
    rendered = env.get_template("marionette_config.h.j2").render(**_build_template_context(config))
    header_path = output_dir / "marionette_config.h"
    header_path.write_text(rendered, encoding="utf-8")
    return header_path


def generate_ts_bindings(config: MarionetteConfig, output_dir: Path) -> list[Path]:
    """Emit ``marionette.types.ts`` and ``marionette.client.ts`` into ``output_dir``."""
    output_dir.mkdir(parents=True, exist_ok=True)
    env = _create_template_env()
    context = _build_template_context(config)
    written: list[Path] = []
    for template_name, filename in (
        ("marionette.types.ts.j2", "marionette.types.ts"),
        ("marionette.client.ts.j2", "marionette.client.ts"),
    ):
        rendered = env.get_template(template_name).render(**context)
        out_path = output_dir / filename
        out_path.write_text(rendered, encoding="utf-8")
        written.append(out_path)
    return sorted(written)


def sync_generated(
    config: MarionetteConfig,
    workspace_root: Path,
    *,
    include_mcu: bool = True,
    include_ts: bool = True,
) -> list[Path]:
    """Generate ROS 2 params, MCU header, and TS bindings in ``.marionette/generated``."""
    generated_dir = workspace_root / ".marionette" / "generated"
    written = generate_ros_params(config, generated_dir)
    if include_mcu:
        written.append(generate_mcu_header(config, generated_dir))
    if include_ts:
        written.extend(generate_ts_bindings(config, generated_dir))
    return sorted(written)


__all__ = [
    "TEMPLATES_DIR",
    "compute_config_sha256",
    "generate_mcu_header",
    "generate_ros_params",
    "generate_ts_bindings",
    "sync_generated",
]
