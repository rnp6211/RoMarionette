"""Workspace discovery, managed-block patching, initialization, and readiness checks."""

import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError
from ruamel.yaml import YAML, YAMLError

from romarionette.core.sim.chaos.profiles import hydrate_chaos_profile
from romarionette.core.workspace.codegen import (
    check_client_generated_freshness,
    check_generated_freshness,
    sync_client_generated,
    sync_generated,
)
from romarionette.core.workspace.refs import get_target_profile, sync_refs
from romarionette.core.workspace.schema import (
    MarionetteConfig,
    load_client_config,
    load_workspace_config,
)
from romarionette.core.workspace.skills import (
    MANAGED_PREFIX,
    check_agent_skills_freshness,
    list_bundled_skills,
    manifest_claude_slugs,
    resolve_skills,
    sync_agent_skills,
)

GITIGNORE_START = "# >>> marionette >>>"
GITIGNORE_END = "# <<< marionette <<<"
AGENTS_START = "<!-- MARIONETTE:START -->"
AGENTS_END = "<!-- MARIONETTE:END -->"
CLAUDE_START = "<!-- MARIONETTE:START -->"
CLAUDE_END = "<!-- MARIONETTE:END -->"

_GITIGNORE_ENTRIES: tuple[str, ...] = (
    ".marionette/",
    ".marionette/refs/",
    ".marionette/generated/",
    ".marionette/artifacts/",
    ".marionette/client_dist/",
    ".marionette/exports/",
    ".marionette/skills_manifest.json",
    ".agents/skills/marionette-*/",
    ".claude/skills/marionette-*/",
)

_VALID_ROLES = frozenset({"robot", "client"})
_VALID_CLIENT_LANGUAGES = frozenset({"python", "typescript", "generic"})


@dataclass(frozen=True, slots=True)
class DoctorCheck:
    """Result of a single workspace or environment health check."""

    name: str
    ok: bool
    detail: str


def _find_marker_span(text: str, start_marker: str, end_marker: str) -> tuple[int, int] | None:
    """Return ``(start_idx, end_idx)`` if both markers appear with start before end."""
    start_idx = text.find(start_marker)
    if start_idx == -1:
        return None
    end_idx = text.find(end_marker, start_idx + len(start_marker))
    if end_idx == -1:
        return None
    return start_idx, end_idx


def patch_managed_block(
    existing: str,
    start_marker: str,
    end_marker: str,
    block_body: str,
) -> str:
    """Insert or replace a marker-delimited block while preserving all outside content."""
    body = block_body.strip("\r\n")
    managed_block = (
        f"{start_marker}\n{body}\n{end_marker}" if body else f"{start_marker}\n{end_marker}"
    )

    span = _find_marker_span(existing, start_marker, end_marker)
    if span is not None:
        start_idx, end_idx = span
        return f"{existing[:start_idx]}{managed_block}{existing[end_idx + len(end_marker) :]}"

    if not existing:
        return f"{managed_block}\n"
    if existing.endswith("\n\n"):
        separator = ""
    elif existing.endswith("\n"):
        separator = "\n"
    else:
        separator = "\n\n"
    return f"{existing}{separator}{managed_block}\n"


def _patch_file(path: Path, start_marker: str, end_marker: str, block_body: str) -> Path:
    """Read, patch a managed block, and write ``path`` back if changed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text(encoding="utf-8") if path.is_file() else ""
    updated = patch_managed_block(existing, start_marker, end_marker, block_body)
    if updated != existing or not path.exists():
        path.write_text(updated, encoding="utf-8")
    return path


def expected_gitignore_text(workspace_root: Path) -> str:
    """Return the ``.gitignore`` content a sync would produce for ``workspace_root``."""
    entries = list(_GITIGNORE_ENTRIES)
    for slug in manifest_claude_slugs(workspace_root):
        if slug.startswith(MANAGED_PREFIX):
            continue
        mirror_entry = f".claude/skills/{slug}/"
        if mirror_entry not in entries:
            entries.append(mirror_entry)
    path = workspace_root / ".gitignore"
    existing = path.read_text(encoding="utf-8") if path.is_file() else ""
    return patch_managed_block(existing, GITIGNORE_START, GITIGNORE_END, "\n".join(entries))


def patch_gitignore(workspace_root: Path) -> Path:
    """Write or update the Marionette managed block in ``.gitignore``."""
    path = workspace_root / ".gitignore"
    existing = path.read_text(encoding="utf-8") if path.is_file() else None
    updated = expected_gitignore_text(workspace_root)
    if updated != existing:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(updated, encoding="utf-8")
    return path


def patch_agents_md(workspace_root: Path, profile: str) -> Path:
    """Write or update the Marionette managed block in ``AGENTS.md``."""
    lines = [
        "## Marionette Workspace Context",
        "",
        f"- **Active Target Profile:** `{profile}`",
        "- **Reference Index:** `.marionette/refs/INDEX.md`",
        "",
        "### Testing & Integrity Rules",
        "",
        "- **Strict phase separation:** Never modify test files and production code in the same task unless explicitly told to do so.",
        "- **Stop and propose:** If an existing test appears outdated or contradicts the spec during an implementation task, STOP immediately without editing the test. Explain the conflict and wait for approval.",
        "- **No implementation shortcuts:** Never hardcode test fixture values, branch on test/CI env vars (`PYTEST`, `CI`, `MOCK`), reference `chaos` topics in robot nodes, or swallow errors with silent `except: pass`.",
        "- **Required verification:** Run `romarionette audit` and the full test suite before claiming completion. Do not cherry-pick subsets.",
        "- **Honest reporting:** List exact files changed and any failing, skipped, or offline/mocked tests.",
        "",
        "### Skill Routing Table",
        "",
        "| Skill | Scope | Path |",
        "| --- | --- | --- |",
    ]
    for slug, skill in resolve_skills(workspace_root).items():
        description = skill.description.replace("|", "\\|")
        lines.append(f"| `{slug}` | {description} | `.agents/skills/{slug}/SKILL.md` |")
    return _patch_file(
        workspace_root / "AGENTS.md",
        AGENTS_START,
        AGENTS_END,
        "\n".join(lines),
    )


def patch_claude_md(workspace_root: Path) -> Path:
    """Write or update the Claude Code managed block importing ``@AGENTS.md``."""
    return _patch_file(
        workspace_root / "CLAUDE.md",
        CLAUDE_START,
        CLAUDE_END,
        "@AGENTS.md",
    )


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


def _check_managed_file(
    path: Path,
    check_name: str,
    start_marker: str,
    end_marker: str,
) -> DoctorCheck:
    """Verify that ``path`` exists and contains a well-ordered managed block."""
    if not path.is_file():
        return DoctorCheck(name=check_name, ok=False, detail=f"Missing {path.name}.")
    text = path.read_text(encoding="utf-8")
    if _find_marker_span(text, start_marker, end_marker) is None:
        return DoctorCheck(
            name=check_name,
            ok=False,
            detail=f"{path.name} is missing Marionette managed markers.",
        )
    return DoctorCheck(name=check_name, ok=True, detail=f"{path.name} contains managed block.")


def _run_hardware_probes(
    config: Any,
    *,
    workspace_root: Path | None = None,
    robot_id: str | None = None,
    dev_root: Path | None = None,
    sysfs_root: Path | None = None,
    cmd_runner: Any | None = None,
) -> list[DoctorCheck]:
    """Run real hardware probes for ``doctor --profile hw`` with injectable test seams."""
    import hashlib
    import subprocess
    from pathlib import PurePosixPath

    from romarionette.core.hardware.dds import probe_dds_peers

    if robot_id is not None:
        if robot_id not in config.robots:
            raise KeyError(f"Unknown robot_id {robot_id!r} in marionette.yaml.")
        target_robots = [(robot_id, config.robots[robot_id])]
    else:
        target_robots = sorted(config.robots.items())

    devices_dir = dev_root or Path("/dev")
    usb_sysfs = sysfs_root or Path("/sys/bus/usb-serial/devices")
    run_cmd = cmd_runner if callable(cmd_runner) else subprocess.run

    missing_symlinks: list[str] = []
    missing_videos: list[str] = []
    bad_latency: list[str] = []
    bad_models: list[str] = []
    checked_models = 0
    dds_peers_to_probe: list[str] = []

    for rid, robot in target_robots:
        for dev in robot.devices:
            if dev.symlink:
                sym_name = dev.symlink.strip().removeprefix("/dev/").strip("/")
                if sym_name and not (devices_dir / sym_name).exists():
                    missing_symlinks.append(f"{rid}:/dev/{sym_name}")
            kernel = PurePosixPath(dev.path.strip()).name
            if kernel.startswith("video") and not (devices_dir / kernel).exists():
                missing_videos.append(f"{rid}:/dev/{kernel}")
            if dev.latency_ms is not None and kernel:
                timer_path = usb_sysfs / kernel / "latency_timer"
                if timer_path.is_file():
                    try:
                        actual_ms = int(timer_path.read_text(encoding="utf-8").strip())
                    except (OSError, ValueError):
                        bad_latency.append(f"{kernel}:unreadable")
                    else:
                        if actual_ms > dev.latency_ms:
                            bad_latency.append(f"{kernel}:{actual_ms}ms>limit({dev.latency_ms}ms)")
        if workspace_root is not None:
            for model_name in robot.models:
                checked_models += 1
                model_cfg = config.models.get(model_name)
                if model_cfg is None:
                    bad_models.append(f"{rid}:{model_name}:undeclared")
                    continue
                model_path = workspace_root / model_cfg.path
                if not model_path.is_file():
                    bad_models.append(f"{rid}:{model_name}:missing")
                    continue
                digest = hashlib.sha256(model_path.read_bytes()).hexdigest().lower()
                if digest != model_cfg.sha256.strip().lower():
                    bad_models.append(f"{rid}:{model_name}:sha256_mismatch")
        if robot.dds.mode == "unicast_peers" and robot.dds.peers:
            dds_peers_to_probe.extend(robot.dds.peers)

    checks: list[DoctorCheck] = [
        DoctorCheck(
            name="hw_devices",
            ok=not missing_symlinks,
            detail=(
                "All configured /dev/marionette_* symlinks exist."
                if not missing_symlinks
                else (
                    f"Missing symlink(s): {', '.join(missing_symlinks)}. "
                    "Run `udevadm control --reload-rules && udevadm trigger`."
                )
            ),
        ),
        DoctorCheck(
            name="hw_video_devices",
            ok=not missing_videos,
            detail=(
                "All declared /dev/video* devices exist."
                if not missing_videos
                else f"Missing video device(s): {', '.join(missing_videos)}."
            ),
        ),
        DoctorCheck(
            name="hw_latency_timer",
            ok=not bad_latency,
            detail=(
                "All checked USB-serial latency_timer values meet budget."
                if not bad_latency
                else f"High latency_timer: {', '.join(bad_latency)}."
            ),
        ),
    ]

    chrony_ok = False
    chrony_detail = "chronyc/timedatectl not available."
    try:
        proc = run_cmd(["chronyc", "tracking"], capture_output=True, text=True, check=False)
        out = str(getattr(proc, "stdout", "") or "")
        if getattr(proc, "returncode", 1) == 0 and "not synchronised" not in out.lower():
            if "leap status" in out.lower() and "normal" in out.lower():
                chrony_ok = True
                chrony_detail = "Clock synchronized (chronyc tracking: Leap status Normal)."
            else:
                chrony_detail = f"chronyc tracking not synchronized: {out.strip() or 'unknown'}"
        else:
            chrony_detail = f"chronyc tracking not synchronized: {out.strip() or 'rc!=0'}"
    except OSError:
        try:
            proc = run_cmd(
                ["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
                capture_output=True,
                text=True,
                check=False,
            )
            out = str(getattr(proc, "stdout", "") or "").strip().lower()
            chrony_ok = getattr(proc, "returncode", 1) == 0 and out == "yes"
            chrony_detail = (
                "Clock synchronized (timedatectl NTPSynchronized=yes)."
                if chrony_ok
                else f"Clock not synchronized (NTPSynchronized={out or 'unknown'})."
            )
        except OSError:
            pass
    checks.append(DoctorCheck(name="hw_chrony", ok=chrony_ok, detail=chrony_detail))
    if checked_models > 0:
        checks.append(
            DoctorCheck(
                name="hw_models_sha256",
                ok=not bad_models,
                detail=(
                    f"All {checked_models} model artifact(s) match declared SHA-256."
                    if not bad_models
                    else f"Model integrity issue(s): {', '.join(bad_models)}."
                ),
            )
        )
    if dds_peers_to_probe:
        probe_res = probe_dds_peers(sorted(set(dds_peers_to_probe)))
        unreachable = [addr for addr, ok in sorted(probe_res.items()) if not ok]
        checks.append(
            DoctorCheck(
                name="hw_dds_peers",
                ok=not unreachable,
                detail=(
                    f"All {len(probe_res)} DDS peer(s) reachable."
                    if not unreachable
                    else f"Unreachable DDS peer(s): {', '.join(unreachable)}."
                ),
            )
        )
    return checks


def _is_valid_ros_msg_type(msg_type: str) -> bool:
    """Return True when ``msg_type`` matches ``pkg/msg/Name`` with non-empty segments."""
    parts = msg_type.split("/")
    return (
        len(parts) == 3
        and all(part != "" and part == part.strip() for part in parts)
        and parts[1] == "msg"
    )


def _check_chaos_profiles(config: MarionetteConfig) -> DoctorCheck:
    """Validate declared ``chaos.profiles`` relay topic syntax and runtime hydration."""
    profiles = config.chaos.profiles
    if not profiles:
        return DoctorCheck(
            name="chaos_profiles_valid",
            ok=True,
            detail="no chaos profiles declared",
        )

    issues: list[str] = []
    for name, profile_cfg in profiles.items():
        for idx, relay in enumerate(profile_cfg.relays):
            if not relay.input_topic.startswith("/"):
                issues.append(
                    f"profile {name!r} relay[{idx}]: input_topic {relay.input_topic!r} must start with '/'"
                )
            if not relay.output_topic.startswith("/"):
                issues.append(
                    f"profile {name!r} relay[{idx}]: output_topic {relay.output_topic!r} must start with '/'"
                )
            if relay.input_topic == relay.output_topic:
                issues.append(
                    f"profile {name!r} relay[{idx}]: input_topic and output_topic must differ ({relay.input_topic!r})"
                )
            if not _is_valid_ros_msg_type(relay.msg_type):
                issues.append(
                    f"profile {name!r} relay[{idx}]: msg_type {relay.msg_type!r} must match 'pkg/msg/Name'"
                )
        try:
            hydrate_chaos_profile(name, profile_cfg)
        except Exception as exc:  # noqa: BLE001
            issues.append(f"profile {name!r}: {exc}")

    if issues:
        return DoctorCheck(
            name="chaos_profiles_valid",
            ok=False,
            detail="; ".join(issues),
        )
    return DoctorCheck(
        name="chaos_profiles_valid",
        ok=True,
        detail=f"Validated {len(profiles)} chaos profile(s).",
    )


def run_doctor(
    workspace_root: Path,
    *,
    profile: str = "sim",
    robot_id: str | None = None,
    dev_root: Path | None = None,
    sysfs_root: Path | None = None,
    cmd_runner: Any | None = None,
) -> list[DoctorCheck]:
    """Run workspace manifest, Python, managed-file, and optional hardware health checks."""
    robot_manifest = workspace_root / "marionette.yaml"
    client_manifest = workspace_root / "marionette-client.yaml"

    found_manifests = [path.name for path in (robot_manifest, client_manifest) if path.is_file()]
    checks: list[DoctorCheck] = [
        DoctorCheck(
            name="manifest_exists",
            ok=bool(found_manifests),
            detail=(
                f"Found {', '.join(found_manifests)}."
                if found_manifests
                else "Missing marionette.yaml or marionette-client.yaml."
            ),
        ),
        DoctorCheck(
            name="python_version",
            ok=sys.version_info >= (3, 10),
            detail=(
                f"Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
            ),
        ),
        _check_managed_file(
            workspace_root / ".gitignore",
            "gitignore_managed",
            GITIGNORE_START,
            GITIGNORE_END,
        ),
        _check_managed_file(
            workspace_root / "AGENTS.md",
            "agents_md_managed",
            AGENTS_START,
            AGENTS_END,
        ),
        _check_managed_file(
            workspace_root / "CLAUDE.md",
            "claude_md_managed",
            CLAUDE_START,
            CLAUDE_END,
        ),
    ]

    skills_fresh, skill_issues = check_agent_skills_freshness(workspace_root)
    bundled_count = len(list_bundled_skills())
    checks.append(
        DoctorCheck(
            name="skills_agent_freshness",
            ok=skills_fresh,
            detail=(
                f"All {bundled_count} bundled skills and agent mirrors are fresh."
                if skills_fresh
                else f"{'; '.join(skill_issues)}. Run `romarionette skills sync`."
            ),
        )
    )

    if robot_manifest.is_file():
        try:
            config = load_workspace_config(robot_manifest)
        except (OSError, ValidationError, ValueError, YAMLError) as exc:
            checks.append(DoctorCheck(name="manifest_valid", ok=False, detail=str(exc)))
        else:
            checks.append(
                DoctorCheck(
                    name="manifest_valid",
                    ok=True,
                    detail=f"Valid marionette.yaml for project {config.project!r}.",
                )
            )
            checks.append(_check_chaos_profiles(config))
            generated_dir = workspace_root / ".marionette" / "generated"
            if generated_dir.exists():
                is_fresh = check_generated_freshness(config, workspace_root)
                checks.append(
                    DoctorCheck(
                        name="generated-ssot-freshness",
                        ok=is_fresh,
                        detail=(
                            "Generated SSoT files are up to date."
                            if is_fresh
                            else "Generated SSoT files are stale; run `romarionette sync`."
                        ),
                    )
                )
            if profile == "hw":
                checks.extend(
                    _run_hardware_probes(
                        config,
                        workspace_root=workspace_root,
                        robot_id=robot_id,
                        dev_root=dev_root,
                        sysfs_root=sysfs_root,
                        cmd_runner=cmd_runner,
                    )
                )
    elif client_manifest.is_file():
        try:
            client_cfg = load_client_config(client_manifest)
        except (OSError, ValidationError, ValueError, YAMLError) as exc:
            checks.append(DoctorCheck(name="manifest_valid", ok=False, detail=str(exc)))
        else:
            checks.append(
                DoctorCheck(
                    name="manifest_valid",
                    ok=True,
                    detail=f"Valid marionette-client.yaml (contract_source={client_cfg.contract_source}).",
                )
            )
            try:
                is_fresh = check_client_generated_freshness(client_cfg, workspace_root)
            except (FileNotFoundError, ValueError, OSError) as exc:
                checks.append(DoctorCheck(name="generated-ts-freshness", ok=False, detail=str(exc)))
            else:
                checks.append(
                    DoctorCheck(
                        name="generated-ts-freshness",
                        ok=is_fresh,
                        detail=(
                            "Generated TypeScript bindings are up to date."
                            if is_fresh
                            else "Generated TypeScript bindings are stale; run `romarionette sync`."
                        ),
                    )
                )

    return checks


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
