"""ROS 2 parameter YAML, MCU header, and TypeScript client codegen for Marionette."""

import hashlib
import json
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader
from ruamel.yaml import YAML

from romarionette.core.workspace.schema import (
    MarionetteClientConfig,
    MarionetteConfig,
    load_client_config,
    load_workspace_config,
)
from romarionette.core.workspace.skills import sync_agent_skills

TEMPLATES_DIR: Path = Path(__file__).resolve().parents[2] / "assets" / "templates"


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
        "topics_json": json.dumps(dict(sorted(config.topics.items()))),
        "models_json": json.dumps(
            {
                name: {"path": m.path, "sha256": m.sha256}
                for name, m in sorted(config.models.items())
            }
        ),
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
                "topics": dict(sorted(config.topics.items())),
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


def generate_python_ssot(config: MarionetteConfig, output_dir: Path) -> Path:
    """Emit ``marionette_topics.py`` SSoT module with topic constants and config SHA-256."""
    output_dir.mkdir(parents=True, exist_ok=True)
    digest = compute_config_sha256(config)
    sub_inputs = {name: list(sub.inputs) for name, sub in sorted(config.subsystems.items())}
    sub_outputs = {name: list(sub.outputs) for name, sub in sorted(config.subsystems.items())}
    models = {name: model.path for name, model in sorted(config.models.items())}
    tf_frames = [list(pair) for pair in config.readiness.tf_frames]
    topics = dict(sorted(config.topics.items()))
    lines = [
        '"""Generated by Marionette from marionette.yaml. Do not edit by hand."""',
        "",
        f"CONFIG_SHA256: str = {digest!r}",
        f"PROJECT: str = {config.project!r}",
        f"READINESS_TOPICS: tuple[str, ...] = {tuple(config.readiness.topics)!r}",
        f"TF_FRAMES: list[list[str]] = {tf_frames!r}",
        f"TOPICS: dict[str, str] = {topics!r}",
        f"SUBSYSTEM_INPUTS: dict[str, list[str]] = {sub_inputs!r}",
        f"SUBSYSTEM_OUTPUTS: dict[str, list[str]] = {sub_outputs!r}",
        f"MODELS: dict[str, str] = {models!r}",
    ]
    for key, topic in topics.items():
        lines.append(f"TOPIC_{key.upper()}: str = {topic!r}")
    lines.append("")
    out_path = output_dir / "marionette_topics.py"
    out_path.write_text("\n".join(lines), encoding="utf-8")
    return out_path


def check_generated_freshness(config: MarionetteConfig, workspace_root: Path) -> bool:
    """Return True if ``.marionette/generated/marionette_topics.py`` matches ``config`` SHA-256."""
    topics_path = workspace_root / ".marionette" / "generated" / "marionette_topics.py"
    if not topics_path.is_file():
        return False
    expected = f"CONFIG_SHA256: str = {compute_config_sha256(config)!r}"
    return expected in topics_path.read_text(encoding="utf-8")


def resolve_client_contract(
    client_config: MarionetteClientConfig,
    workspace_root: Path,
) -> MarionetteConfig:
    """Resolve ``client_config.contract_source`` to a loaded ``MarionetteConfig``."""
    raw = client_config.contract_source.strip()
    if "://" in raw or raw.startswith("github:"):
        raise ValueError(
            f"Remote contract_source {raw!r} is not yet supported locally; "
            "point to a local marionette.yaml path."
        )
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = (workspace_root / candidate).resolve()
    if not candidate.is_file():
        raise FileNotFoundError(f"Client contract_source not found: {candidate}")
    return load_workspace_config(candidate)


def generate_client_contract_json(config: MarionetteConfig, output_dir: Path) -> Path:
    """Emit universal ``marionette.contract.json`` for any client language."""
    output_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "project": config.project,
        "target_profile": config.target.profile,
        "config_sha256": compute_config_sha256(config),
        "topics": dict(sorted(config.topics.items())),
        "models": {
            name: {"path": m.path, "sha256": m.sha256} for name, m in sorted(config.models.items())
        },
        "robots": sorted(config.robots),
        "subsystems": sorted(config.subsystems),
    }
    out_path = output_dir / "marionette.contract.json"
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return out_path


def sync_client_generated(
    client_config: MarionetteClientConfig,
    workspace_root: Path,
) -> list[Path]:
    """Emit universal ``marionette.contract.json`` and optional language bindings."""
    robot_cfg = resolve_client_contract(client_config, workspace_root)
    out_dir = workspace_root / client_config.generated_dir
    written = [generate_client_contract_json(robot_cfg, out_dir)]
    if client_config.language == "typescript":
        written.extend(generate_ts_bindings(robot_cfg, out_dir))
    return sorted(written)


def check_client_generated_freshness(
    client_config: MarionetteClientConfig,
    workspace_root: Path,
) -> bool:
    """Return True if generated ``marionette.contract.json`` matches contract SHA-256."""
    contract_path = workspace_root / client_config.generated_dir / "marionette.contract.json"
    if not contract_path.is_file():
        return False
    robot_cfg = resolve_client_contract(client_config, workspace_root)
    try:
        data = json.loads(contract_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return data.get("config_sha256") == compute_config_sha256(robot_cfg)


def sync_generated(
    config: MarionetteConfig,
    workspace_root: Path,
    *,
    include_mcu: bool = True,
    include_ts: bool = False,
) -> list[Path]:
    """Generate role-scoped robot artifacts (ROS 2 params, Python SSoT, MCU header) in ``.marionette/generated``."""
    generated_dir = workspace_root / ".marionette" / "generated"
    written = generate_ros_params(config, generated_dir)
    written.append(generate_python_ssot(config, generated_dir))
    if include_mcu:
        written.append(generate_mcu_header(config, generated_dir))
    if include_ts:
        written.extend(generate_ts_bindings(config, generated_dir))
    return sorted(written)


def sync_workspace(workspace_root: Path) -> list[Path]:
    """Dispatch codegen strictly by workspace role and refresh cross-agent skills."""
    robot_manifest = workspace_root / "marionette.yaml"
    client_manifest = workspace_root / "marionette-client.yaml"
    if client_manifest.is_file() and not robot_manifest.is_file():
        written = sync_client_generated(load_client_config(client_manifest), workspace_root)
    else:
        written = sync_generated(load_workspace_config(robot_manifest), workspace_root)
    report = sync_agent_skills(workspace_root)
    return sorted([*written, *report.written, *report.mirrored])


__all__ = [
    "TEMPLATES_DIR",
    "check_client_generated_freshness",
    "check_generated_freshness",
    "compute_config_sha256",
    "generate_mcu_header",
    "generate_python_ssot",
    "generate_ros_params",
    "generate_ts_bindings",
    "resolve_client_contract",
    "sync_client_generated",
    "sync_generated",
    "sync_workspace",
]
