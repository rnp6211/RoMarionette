"""Target LTS profile registry and `.marionette/refs/` synchronization."""

import os
import shutil
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from romarionette.core.workspace.schema import RefSourceConfig, TargetProfileName

INDEX_FILENAME = "INDEX.md"


@dataclass(frozen=True, slots=True)
class TargetProfileSpec:
    """Canonical LTS target OS, ROS 2 distribution, Gazebo, and EOL metadata."""

    profile: TargetProfileName
    ubuntu: str
    ros_distro: str
    gazebo: str
    eol: str


TARGET_PROFILES: dict[str, TargetProfileSpec] = {
    "humble-fortress": TargetProfileSpec(
        profile="humble-fortress",
        ubuntu="22.04",
        ros_distro="humble",
        gazebo="fortress",
        eol="May 2027",
    ),
    "jazzy-harmonic": TargetProfileSpec(
        profile="jazzy-harmonic",
        ubuntu="24.04",
        ros_distro="jazzy",
        gazebo="harmonic",
        eol="May 2029",
    ),
    "lyrical-jetty": TargetProfileSpec(
        profile="lyrical-jetty",
        ubuntu="26.04",
        ros_distro="lyrical",
        gazebo="jetty",
        eol="May 2031",
    ),
}


def get_target_profile(profile: str) -> TargetProfileSpec:
    """Return the canonical spec for `profile` or raise `ValueError` if unknown."""
    spec = TARGET_PROFILES.get(profile)
    if spec is None:
        supported = ", ".join(sorted(TARGET_PROFILES))
        raise ValueError(f"Unknown target profile {profile!r}. Expected one of: {supported}.")
    return spec


def build_index_markdown(
    refs_dir: Path,
    profile: TargetProfileSpec,
    *,
    ros_status: str | None = None,
    dep_warnings: Sequence[str] = (),
) -> str:
    """Generate deterministic Markdown indexing the active profile and synced files."""
    if refs_dir.exists():
        relative_files = sorted(
            path.relative_to(refs_dir).as_posix()
            for path in refs_dir.rglob("*")
            if path.is_file()
            and ".git" not in path.relative_to(refs_dir).parts
            and path.relative_to(refs_dir).as_posix() != INDEX_FILENAME
        )
    else:
        relative_files = []

    dep_files = [p for p in relative_files if p.startswith("deps/")]
    example_files = [
        p
        for p in relative_files
        if p.startswith(("romarionette/docker/", "romarionette/examples/"))
    ]
    self_files = [
        p
        for p in relative_files
        if p.startswith("romarionette/")
        and not p.startswith(("romarionette/docker/", "romarionette/examples/"))
    ]
    ros_files = [p for p in relative_files if not p.startswith(("deps/", "romarionette/"))]

    lines = [
        "# Marionette Reference Index",
        "",
        f"- **Target Profile:** `{profile.profile}`",
        f"- **Ubuntu:** `{profile.ubuntu}`",
        f"- **ROS 2 Distro:** `{profile.ros_distro}`",
        f"- **Gazebo:** `{profile.gazebo}`",
        f"- **EOL:** `{profile.eol}`",
        "",
        "## ROS 2 / Gazebo Refs",
        "",
    ]
    if ros_files:
        if ros_status:
            lines.append(f"Status: {ros_status}")
            lines.append("")
        lines.extend(f"- `{rel_path}`" for rel_path in ros_files)
    else:
        status = ros_status or (
            f"NOT SYNCED — run `romarionette refs sync` inside a ROS 2 {profile.ros_distro} "
            "container, pass `--source`, or configure `refs.sources` in `marionette.yaml`."
        )
        lines.append(f"Status: {status}")

    lines.extend(["", "## Project Dependency Refs (`deps/`)", ""])
    if dep_files:
        lines.extend(f"- `{rel_path}`" for rel_path in dep_files)
    if dep_warnings:
        for warn in dep_warnings:
            lines.append(f"- {warn}")
    if not dep_files and not dep_warnings:
        lines.append("_No project dependency repositories configured in `refs.sources`._")

    lines.extend(["", "## RoMarionette CLI & API Refs (`romarionette/`)", ""])
    if self_files:
        cli_ref = "romarionette/CLI_REFERENCE.md"
        if cli_ref in self_files:
            lines.append(f"- **`{cli_ref}`** _(generated full CLI command & flag reference)_")
        lines.extend(f"- `{rel_path}`" for rel_path in self_files if rel_path != cli_ref)
    else:
        lines.append("_No RoMarionette API refs synced._")

    lines.extend(
        [
            "",
            "## RoMarionette Docker & Example Blueprints (`romarionette/docker/`, `romarionette/examples/`)",
            "",
        ]
    )
    if example_files:
        lines.extend(f"- `{rel_path}`" for rel_path in example_files)
    else:
        lines.append("_No Docker or example blueprints synced._")

    lines.append("")
    return "\n".join(lines)


def _make_writable(path: Path) -> None:
    """Restore owner write permission so read-only files can be overwritten or unlinked."""
    if path.is_symlink() or not path.exists():
        return
    current_mode = stat.S_IMODE(path.stat().st_mode)
    os.chmod(path, current_mode | stat.S_IWRITE)


def _make_read_only(path: Path) -> None:
    """Mark a file read-only on both POSIX and Windows."""
    if path.is_symlink() or not path.is_file():
        return
    os.chmod(path, stat.S_IREAD)


def _clear_directory(directory: Path) -> None:
    """Remove all contents of `directory`, restoring write permissions before unlinking."""
    if not directory.exists():
        return
    for root, dirs, files in os.walk(directory, topdown=False):
        root_path = Path(root)
        for name in files:
            file_path = root_path / name
            _make_writable(file_path)
            file_path.unlink()
        for name in dirs:
            dir_path = root_path / name
            if dir_path.is_symlink():
                dir_path.unlink()
            else:
                _make_writable(dir_path)
                dir_path.rmdir()


def _copy_source_files(source_dir: Path, refs_dir: Path) -> None:
    """Replace `refs_dir` contents with files copied from `source_dir`."""
    if not source_dir.exists():
        raise FileNotFoundError(f"Reference source directory does not exist: {source_dir}")
    if not source_dir.is_dir():
        raise NotADirectoryError(f"Reference source path is not a directory: {source_dir}")

    _clear_directory(refs_dir)
    refs_dir.mkdir(parents=True, exist_ok=True)

    for src_file in sorted(source_dir.rglob("*")):
        if not src_file.is_file():
            continue
        rel_path = src_file.relative_to(source_dir)
        if rel_path.as_posix() == INDEX_FILENAME:
            continue
        dest_file = refs_dir / rel_path
        dest_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, dest_file)


_EXAMPLE_SKIP_DIRS = frozenset(
    {
        ".git",
        ".marionette",
        ".agents",
        ".claude",
        ".venv",
        ".pytest_cache",
        "__pycache__",
        "build",
        "install",
        "log",
        "dist",
        "node_modules",
    }
)
_REF_EXAMPLES = (
    "warehouse_fleet_sample",
    "warehouse_python_client_sample",
    "warehouse_client_sample",
)


def _resolve_asset_dir(pkg_root: Path, bundled_name: str, repo_subdir: str) -> Path | None:
    """Resolve bundled wheel directory first, falling back to repo root for editable installs."""
    bundled = pkg_root / bundled_name
    if bundled.is_dir():
        return bundled
    if len(pkg_root.parents) >= 2:
        repo_candidate = pkg_root.parents[1] / repo_subdir
        if repo_candidate.is_dir():
            return repo_candidate
    return None


def _copy_clean_tree(src_root: Path, dest_root: Path) -> None:
    """Copy files from ``src_root`` into ``dest_root`` pruning generated/cache directories."""
    for dirpath, dirnames, filenames in os.walk(src_root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in _EXAMPLE_SKIP_DIRS)
        current = Path(dirpath)
        rel_dir = current.relative_to(src_root)
        for name in sorted(filenames):
            src_file = current / name
            if src_file.is_symlink() or not src_file.is_file():
                continue
            target = dest_root / rel_dir / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, target)


def generate_cli_reference_markdown() -> str:
    """Introspect the Typer CLI app and emit a deterministic Markdown command reference."""
    import typer.main

    from romarionette.cli.main import app

    root_cmd = typer.main.get_command(app)
    lines = [
        "# RoMarionette CLI Reference",
        "",
        "Auto-generated from `romarionette.cli.main:app` during `romarionette refs sync`.",
        "",
    ]

    def _emit_command(prefix: str, cmd: object) -> None:
        raw_help = str(getattr(cmd, "help", "") or "").strip()
        help_text = raw_help.splitlines()[0] if raw_help else ""
        lines.append(f"## `{prefix}`")
        lines.append("")
        if help_text:
            lines.append(help_text)
            lines.append("")
        params = list(getattr(cmd, "params", ()))
        opts = [
            p
            for p in params
            if getattr(p, "param_type_name", None) == "option"
            and getattr(p, "name", None) != "help"
        ]
        args = [p for p in params if getattr(p, "param_type_name", None) == "argument"]
        if args:
            lines.append("Arguments:")
            for arg in args:
                req = " (required)" if getattr(arg, "required", False) else ""
                lines.append(f"- `{getattr(arg, 'name', '')}`{req}")
            lines.append("")
        if opts:
            lines.append("| Option | Type | Default | Description |")
            lines.append("| --- | --- | --- | --- |")
            for opt in opts:
                all_opts = (*getattr(opt, "opts", ()), *getattr(opt, "secondary_opts", ()))
                flags = ", ".join(f"`{f}`" for f in all_opts)
                opt_default = getattr(opt, "default", None)
                default = f"`{opt_default}`" if opt_default is not None else "—"
                desc = (
                    str(getattr(opt, "help", "") or "")
                    .replace("|", "\\|")
                    .replace("\n", " ")
                    .strip()
                )
                opt_type = getattr(opt, "type", None)
                type_name = (
                    str(getattr(opt_type, "name", "text")) if opt_type is not None else "text"
                )
                lines.append(f"| {flags} | `{type_name}` | {default} | {desc} |")
            lines.append("")

    if hasattr(root_cmd, "commands"):
        commands = getattr(root_cmd, "commands", {})
        for name in sorted(commands):
            sub = commands[name]
            if hasattr(sub, "commands"):
                sub_commands = getattr(sub, "commands", {})
                for sub_name in sorted(sub_commands):
                    _emit_command(f"romarionette {name} {sub_name}", sub_commands[sub_name])
            else:
                _emit_command(f"romarionette {name}", sub)

    return "\n".join(lines).rstrip() + "\n"


def sync_marionette_self_refs(refs_dir: Path) -> Path:
    """Mirror installed ``romarionette`` API modules, CLI reference, Docker, and 3 examples."""
    import romarionette

    pkg_root = Path(romarionette.__file__).resolve().parent
    dest_root = refs_dir / "romarionette"
    if dest_root.exists():
        _clear_directory(dest_root)
    dest_root.mkdir(parents=True, exist_ok=True)
    for subdir_name in ("core", "agent", "pytest_plugin", "cli"):
        src_sub = pkg_root / subdir_name
        if not src_sub.is_dir():
            continue
        for py_file in sorted(src_sub.rglob("*.py")):
            if "__pycache__" in py_file.parts:
                continue
            rel = py_file.relative_to(pkg_root)
            target = dest_root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(py_file, target)

    (dest_root / "CLI_REFERENCE.md").write_text(
        generate_cli_reference_markdown(),
        encoding="utf-8",
    )

    docker_src = _resolve_asset_dir(pkg_root, "_bundled_docker", ".docker")
    if docker_src is not None:
        _copy_clean_tree(docker_src, dest_root / "docker")

    examples_src = _resolve_asset_dir(pkg_root, "_bundled_examples", "examples")
    if examples_src is not None:
        for example_name in _REF_EXAMPLES:
            src_example = examples_src / example_name
            if src_example.is_dir():
                _copy_clean_tree(src_example, dest_root / "examples" / example_name)

    return dest_root


def resolve_workspace_refs_context(
    workspace_root: Path,
    *,
    target_override: str | None = None,
) -> tuple[str, list[RefSourceConfig]]:
    """Resolve ``(profile, ref_sources)`` for either a robot or client workspace."""
    from romarionette.core.workspace.schema import (
        load_client_config,
        load_workspace_config,
    )

    robot_manifest = workspace_root / "marionette.yaml"
    client_manifest = workspace_root / "marionette-client.yaml"
    if robot_manifest.is_file():
        cfg = load_workspace_config(robot_manifest)
        profile = target_override if target_override is not None else cfg.target.profile
        return profile, list(cfg.refs.sources)
    if client_manifest.is_file():
        client_cfg = load_client_config(client_manifest)
        sources: list[RefSourceConfig] = []
        profile = target_override or "humble-fortress"
        contract_path = (workspace_root / client_cfg.contract_source).resolve()
        if contract_path.is_file():
            robot_cfg = load_workspace_config(contract_path)
            if target_override is None:
                profile = robot_cfg.target.profile
            sources.extend(robot_cfg.refs.sources)
        seen = {s.name for s in sources}
        for local_src in client_cfg.refs.sources:
            if local_src.name not in seen:
                sources.append(local_src)
                seen.add(local_src.name)
        return profile, sources
    if target_override is not None:
        return target_override, []
    raise FileNotFoundError(
        f"No marionette.yaml or marionette-client.yaml found in {workspace_root}"
    )


def sync_refs(
    workspace_root: Path,
    profile: str,
    *,
    source_dir: Path | None = None,
    dry_run: bool = False,
    include_self_refs: bool = True,
    auto_ros_install: bool = True,
    ref_sources: Sequence[RefSourceConfig] = (),
    git_runner: object | None = None,
    strict_sources: bool = False,
) -> Path:
    """Sync reference materials and `INDEX.md` into `workspace_root/.marionette/refs/`."""
    import subprocess

    spec = get_target_profile(profile)
    refs_dir = workspace_root / ".marionette" / "refs"
    if dry_run:
        return refs_dir

    ros_status: str | None = None
    if source_dir is not None:
        _copy_source_files(source_dir, refs_dir)
        ros_status = f"synced from `{source_dir}`"
    else:
        refs_dir.mkdir(parents=True, exist_ok=True)
        ros_root = Path(f"/opt/ros/{spec.ros_distro}")
        if auto_ros_install and ros_root.is_dir():
            sync_refs_from_ros_install(
                refs_dir, ros_distro=spec.ros_distro, local_ros_root=ros_root
            )
            ros_status = f"synced from `{ros_root}`"

    dep_warnings: list[str] = []
    for src in ref_sources:
        dest = refs_dir / "deps" / src.name
        if dest.exists():
            _clear_directory(dest)
            if dest.is_dir() and not any(dest.iterdir()):
                dest.rmdir()
        try:
            sync_refs_from_git(
                dest,
                repo_url=src.repo_url,
                ref=src.ref,
                sparse_paths=src.sparse_paths,
                runner=git_runner,
            )
        except (OSError, subprocess.CalledProcessError) as exc:
            if strict_sources:
                raise
            if dest.exists():
                _clear_directory(dest)
                if dest.is_dir() and not any(dest.iterdir()):
                    dest.rmdir()
            dep_warnings.append(f"`{src.name}` ({src.repo_url}@{src.ref}): FAILED ({exc})")

    if include_self_refs:
        sync_marionette_self_refs(refs_dir)

    index_path = refs_dir / INDEX_FILENAME
    _make_writable(index_path)
    index_path.write_text(
        build_index_markdown(refs_dir, spec, ros_status=ros_status, dep_warnings=dep_warnings),
        encoding="utf-8",
    )

    for path in refs_dir.rglob("*"):
        if path.is_file():
            _make_read_only(path)

    return refs_dir


def _sparse_paths_require_no_cone(sparse_paths: Sequence[str]) -> bool:
    """Return True when any sparse path looks like a file path rather than a directory."""
    return any(bool(Path(path.rstrip("/")).suffix) for path in sparse_paths)


def sync_refs_from_git(
    refs_dir: Path,
    *,
    repo_url: str,
    ref: str = "main",
    sparse_paths: list[str] | tuple[str, ...] = (),
    runner: object | None = None,
) -> Path:
    """Shallow sparse-checkout reference files from a git repository into ``refs_dir``."""
    import subprocess

    run_fn = runner if callable(runner) else subprocess.run
    refs_dir.mkdir(parents=True, exist_ok=True)
    clone_cmd = [
        "git",
        "clone",
        "--depth",
        "1",
        "--filter=blob:none",
        "--sparse",
        "--branch",
        ref,
        repo_url,
        str(refs_dir),
    ]
    run_fn(clone_cmd, check=True)
    if sparse_paths:
        sparse_cmd = ["git", "-C", str(refs_dir), "sparse-checkout", "set"]
        if _sparse_paths_require_no_cone(sparse_paths):
            sparse_cmd.append("--no-cone")
        sparse_cmd.extend(sparse_paths)
        run_fn(sparse_cmd, check=True)
    return refs_dir


def sync_refs_from_ros_install(
    refs_dir: Path,
    *,
    ros_distro: str,
    local_ros_root: Path | None = None,
) -> Path:
    """Copy ``include/`` and ``msg/srv/action`` defs from a local ROS 2 installation."""
    root = local_ros_root or Path(f"/opt/ros/{ros_distro}")
    if not root.is_dir():
        raise FileNotFoundError(f"ROS installation not found: {root}")
    refs_dir.mkdir(parents=True, exist_ok=True)
    include_dir = root / "include"
    if include_dir.is_dir():
        dest = refs_dir / "include"
        if dest.exists():
            _clear_directory(dest)
        shutil.copytree(include_dir, dest)
    share_dir = root / "share"
    if share_dir.is_dir():
        for subdir_name in ("msg", "srv", "action"):
            for found in share_dir.glob(f"*/{subdir_name}"):
                if found.is_dir():
                    rel = found.relative_to(root)
                    target = refs_dir / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if target.exists():
                        _clear_directory(target)
                    shutil.copytree(found, target)
    return refs_dir


__all__ = [
    "INDEX_FILENAME",
    "TARGET_PROFILES",
    "TargetProfileSpec",
    "build_index_markdown",
    "generate_cli_reference_markdown",
    "get_target_profile",
    "resolve_workspace_refs_context",
    "sync_marionette_self_refs",
    "sync_refs",
    "sync_refs_from_git",
    "sync_refs_from_ros_install",
]
