"""Workspace discovery, initialization, and readiness orchestration."""

import shutil
from pathlib import Path
from typing import Any, Literal

from ruamel.yaml import YAML

from romarionette.core.workspace.codegen import sync_client_generated, sync_generated
from romarionette.core.workspace.doctor import DoctorCheck, run_doctor
from romarionette.core.workspace.patching import (
    AGENTS_END,
    AGENTS_START,
    CLAUDE_END,
    CLAUDE_START,
    GITIGNORE_END,
    GITIGNORE_START,
    expected_gitignore_text,
    patch_agents_md,
    patch_claude_md,
    patch_gitignore,
    patch_managed_block,
)
from romarionette.core.workspace.refs import get_target_profile, sync_refs
from romarionette.core.workspace.schema import load_client_config, load_workspace_config
from romarionette.core.workspace.skills import sync_agent_skills

_VALID_ROLES = frozenset({"robot", "client"})
_VALID_CLIENT_LANGUAGES = frozenset({"python", "typescript", "generic"})


_SKIP_DIRS = frozenset({".git", ".venv", ".marionette", "build", "install", "log", "__pycache__"})


def _scan_root(workspace_root: Path) -> Path:
    """Prefer ``src/`` when present; otherwise scan the repository root."""
    src_dir = workspace_root / "src"
    return src_dir if src_dir.is_dir() else workspace_root


def _iter_workspace_files(workspace_root: Path, suffix: str) -> list[Path]:
    root = _scan_root(workspace_root)
    if not root.is_dir():
        return []
    matches: list[Path] = []
    for path in root.rglob(f"*{suffix}"):
        if not path.is_file():
            continue
        if any(part in _SKIP_DIRS for part in path.relative_to(workspace_root).parts):
            continue
        matches.append(path)
    return sorted(matches)


def detect_ros_packages(workspace_root: Path) -> list[str]:
    """Return sorted ROS package names found under ``src/`` or root (multi-layout)."""
    root = _scan_root(workspace_root)
    if not root.is_dir():
        return []
    packages: set[str] = set()
    for pkg_xml in root.rglob("package.xml"):
        if not pkg_xml.is_file():
            continue
        if any(part in _SKIP_DIRS for part in pkg_xml.relative_to(workspace_root).parts):
            continue
        packages.add(pkg_xml.parent.name)
    return sorted(packages)


def detect_launch_files(workspace_root: Path) -> list[Path]:
    """Return sorted ``*.launch.py`` files under ``src/`` or root."""
    return _iter_workspace_files(workspace_root, ".launch.py")


def detect_world_files(workspace_root: Path) -> list[Path]:
    """Return sorted Gazebo ``*.sdf`` / ``*.world`` files under ``src/`` or root."""
    return sorted(
        _iter_workspace_files(workspace_root, ".sdf")
        + _iter_workspace_files(workspace_root, ".world")
    )


def _write_yaml_if_missing(path: Path, payload: dict[str, Any]) -> None:
    """Write ``payload`` as YAML to ``path`` only when the file does not yet exist."""
    if path.exists():
        return
    yaml = YAML()
    yaml.default_flow_style = False
    yaml.indent(mapping=2, sequence=4, offset=2)
    with path.open("w", encoding="utf-8") as handle:
        yaml.dump(payload, handle)


def init_workspace(
    workspace_root: Path,
    *,
    role: str = "robot",
    target_profile: str = "humble-fortress",
    language: str = "python",
) -> Path:
    """Initialize a robot or client Marionette workspace and patch host files."""
    if role not in _VALID_ROLES:
        supported = ", ".join(sorted(_VALID_ROLES))
        raise ValueError(f"Invalid workspace role {role!r}. Expected one of: {supported}.")
    if role == "client" and language not in _VALID_CLIENT_LANGUAGES:
        supported_langs = ", ".join(sorted(_VALID_CLIENT_LANGUAGES))
        raise ValueError(
            f"Invalid client language {language!r}. Expected one of: {supported_langs}."
        )

    spec = get_target_profile(target_profile)
    workspace_root.mkdir(parents=True, exist_ok=True)

    if role == "robot":
        manifest_path = workspace_root / "marionette.yaml"
        packages = detect_ros_packages(workspace_root)
        worlds = detect_world_files(workspace_root)
        payload: dict[str, Any] = {
            "version": 1,
            "project": workspace_root.name,
            "target": {
                "profile": spec.profile,
                "ubuntu": spec.ubuntu,
                "ros_distro": spec.ros_distro,
                "gazebo": spec.gazebo,
            },
            "readiness": {
                "require_clock": True,
                "topics": ["/odom"],
                "sim_timeout_s": 20.0,
            },
            "topics": {
                "clock": "/clock",
                "odom": "/odom",
                "cmd_vel": "/cmd_vel",
            },
        }
        if worlds:
            payload["simulation"] = {"world_name": worlds[0].stem}
        if packages:
            payload["test_suites"] = {
                "unit": {
                    "runner": "colcon",
                    "packages": packages,
                }
            }
    else:
        manifest_path = workspace_root / "marionette-client.yaml"
        payload = {
            "version": 1,
            "role": "client",
            "contract_source": "../marionette.yaml",
            "language": language,
            "generated_dir": "src/generated",
            "dist_dir": "dist",
        }

    _write_yaml_if_missing(manifest_path, payload)
    patch_gitignore(workspace_root)
    patch_agents_md(workspace_root, target_profile)
    patch_claude_md(workspace_root)
    return manifest_path


def detect_workspace_role(workspace_root: Path) -> Literal["robot", "client"]:
    """Detect whether ``workspace_root`` is a ``robot`` or ``client`` workspace."""
    robot_manifest = workspace_root / "marionette.yaml"
    client_manifest = workspace_root / "marionette-client.yaml"
    if client_manifest.is_file() and not robot_manifest.is_file():
        return "client"
    return "robot"


def ready_workspace(
    workspace_root: Path,
    *,
    ci: bool = False,
    with_client: bool = False,
    client_dist_source: Path | None = None,
) -> list[DoctorCheck]:
    """Hydrate workspace refs, skills, managed files, and generated outputs, then run doctor."""
    from romarionette.core.workspace.refs import resolve_workspace_refs_context

    if detect_workspace_role(workspace_root) == "client":
        client_cfg = load_client_config(workspace_root / "marionette-client.yaml")
        profile, ref_sources = resolve_workspace_refs_context(workspace_root)
        patch_gitignore(workspace_root)
        patch_agents_md(workspace_root, profile)
        patch_claude_md(workspace_root)
        sync_agent_skills(workspace_root)
        if not ci:
            sync_refs(workspace_root, profile, ref_sources=ref_sources)
        sync_client_generated(client_cfg, workspace_root)
        return run_doctor(workspace_root)

    config = load_workspace_config(workspace_root / "marionette.yaml")
    patch_gitignore(workspace_root)
    patch_agents_md(workspace_root, config.target.profile)
    patch_claude_md(workspace_root)
    sync_agent_skills(workspace_root)
    from romarionette.core.workspace.integrity_hook import sync_agent_hooks

    sync_agent_hooks(workspace_root, config)
    if not ci:
        sync_refs(workspace_root, config.target.profile, ref_sources=config.refs.sources)
    sync_generated(config, workspace_root)
    if with_client and client_dist_source is not None and client_dist_source.is_dir():
        dest = workspace_root / ".marionette" / "client_dist"
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(client_dist_source, dest)
    return run_doctor(workspace_root)


__all__ = [
    "AGENTS_END",
    "AGENTS_START",
    "CLAUDE_END",
    "CLAUDE_START",
    "GITIGNORE_END",
    "GITIGNORE_START",
    "DoctorCheck",
    "detect_ros_packages",
    "detect_workspace_role",
    "expected_gitignore_text",
    "init_workspace",
    "patch_agents_md",
    "patch_claude_md",
    "patch_gitignore",
    "patch_managed_block",
    "ready_workspace",
    "run_doctor",
]
