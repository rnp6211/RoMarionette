"""Target LTS profile registry and `.marionette/refs/` synchronization."""

import os
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path

from romarionette.core.schema import TargetProfileName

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


def build_index_markdown(refs_dir: Path, profile: TargetProfileSpec) -> str:
    """Generate deterministic Markdown indexing the active profile and synced files."""
    if refs_dir.exists():
        relative_files = sorted(
            path.relative_to(refs_dir).as_posix()
            for path in refs_dir.rglob("*")
            if path.is_file() and path.relative_to(refs_dir).as_posix() != INDEX_FILENAME
        )
    else:
        relative_files = []

    lines = [
        "# Marionette Reference Index",
        "",
        f"- **Target Profile:** `{profile.profile}`",
        f"- **Ubuntu:** `{profile.ubuntu}`",
        f"- **ROS 2 Distro:** `{profile.ros_distro}`",
        f"- **Gazebo:** `{profile.gazebo}`",
        f"- **EOL:** `{profile.eol}`",
        "",
        "## Reference Files",
        "",
    ]
    if relative_files:
        lines.extend(f"- `{rel_path}`" for rel_path in relative_files)
    else:
        lines.append("_No reference files synced._")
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


def sync_refs(
    workspace_root: Path,
    profile: str,
    *,
    source_dir: Path | None = None,
    dry_run: bool = False,
) -> Path:
    """Sync reference materials and `INDEX.md` into `workspace_root/.marionette/refs/`."""
    spec = get_target_profile(profile)
    refs_dir = workspace_root / ".marionette" / "refs"
    if dry_run:
        return refs_dir

    if source_dir is not None:
        _copy_source_files(source_dir, refs_dir)
    else:
        refs_dir.mkdir(parents=True, exist_ok=True)

    index_path = refs_dir / INDEX_FILENAME
    _make_writable(index_path)
    index_path.write_text(build_index_markdown(refs_dir, spec), encoding="utf-8")

    for path in refs_dir.rglob("*"):
        if path.is_file():
            _make_read_only(path)

    return refs_dir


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
        run_fn(["git", "-C", str(refs_dir), "sparse-checkout", "set", *sparse_paths], check=True)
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
    "get_target_profile",
    "sync_refs",
    "sync_refs_from_git",
    "sync_refs_from_ros_install",
]
