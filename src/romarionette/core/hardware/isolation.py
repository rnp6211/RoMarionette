"""Strict n-robot workspace bucket layout and package.xml dependency isolation."""

from __future__ import annotations

import fnmatch
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

from romarionette.core.workspace.schema import MarionetteConfig


class IsolationViolationError(ValueError):
    """Raised when workspace bucket layout or per-robot package isolation is violated."""


@dataclass(frozen=True, slots=True)
class _IndexedPackage:
    name: str
    bucket: str
    pkg_dir: Path
    pkg_xml: Path


@dataclass(frozen=True, slots=True)
class ResolvedRobotPackages:
    """Isolated package closure resolved for a single physical robot."""

    robot_id: str
    packages: list[str]
    package_paths: dict[str, Path]
    shared_packages: list[str]
    excluded_packages: list[str]


def parse_package_xml_deps(package_xml: Path) -> set[str]:
    """Extract runtime and exported dependency names from a ROS 2 ``package.xml``."""
    root = ET.parse(package_xml).getroot()
    deps: set[str] = set()
    for tag in ("depend", "exec_depend", "build_export_depend", "run_depend"):
        for elem in root.findall(tag):
            text = (elem.text or "").strip()
            if text:
                deps.add(text)
    return deps


def _allowed_buckets(config: MarionetteConfig) -> set[str]:
    buckets = {"shared", "sim"}
    for robot_id, robot in config.robots.items():
        buckets.add(robot.workspace_bucket or robot_id)
    return buckets


def _index_workspace_packages(
    workspace_root: Path,
    config: MarionetteConfig,
) -> tuple[dict[str, _IndexedPackage], list[tuple[Path, str, str]]]:
    """Index all ``src/<bucket>/<pkg>/package.xml`` files and collect bucket violations."""
    src_dir = workspace_root / "src"
    index: dict[str, _IndexedPackage] = {}
    violations: list[tuple[Path, str, str]] = []
    if not src_dir.is_dir():
        return index, violations

    allowed = _allowed_buckets(config)
    for pkg_xml in sorted(src_dir.rglob("package.xml")):
        if not pkg_xml.is_file():
            continue
        rel_dir = pkg_xml.parent.relative_to(src_dir)
        try:
            name_elem = ET.parse(pkg_xml).getroot().find("name")
            pkg_name = (
                (name_elem.text or "").strip() if name_elem is not None else pkg_xml.parent.name
            )
        except ET.ParseError:
            violations.append((pkg_xml, "hw_bucket_layout", f"Invalid XML in {pkg_xml}."))
            continue

        if len(rel_dir.parts) < 2:
            violations.append(
                (
                    pkg_xml,
                    "hw_bucket_layout",
                    (
                        f"Package '{pkg_name}' at src/{rel_dir.as_posix()} is unbucketed. "
                        f"Move it under src/<bucket>/{pkg_name}/ where <bucket> is one of "
                        f"{sorted(allowed)}."
                    ),
                )
            )
            continue

        bucket = rel_dir.parts[0]
        if bucket not in allowed:
            violations.append(
                (
                    pkg_xml,
                    "hw_bucket_layout",
                    (
                        f"Package '{pkg_name}' is in unknown bucket 'src/{bucket}/'. "
                        f"Allowed buckets: {sorted(allowed)}."
                    ),
                )
            )
            continue

        index[pkg_name] = _IndexedPackage(
            name=pkg_name,
            bucket=bucket,
            pkg_dir=pkg_xml.parent,
            pkg_xml=pkg_xml,
        )
    return index, violations


def _resolve_for_robot(
    robot_id: str,
    config: MarionetteConfig,
    index: dict[str, _IndexedPackage],
) -> tuple[ResolvedRobotPackages, list[tuple[Path, str, str]]]:
    robot = config.robots[robot_id]
    own_bucket = robot.workspace_bucket or robot_id
    allowed_for_robot = {own_bucket, "shared"}

    if robot.packages:
        seeds = list(robot.packages)
    else:
        seeds = [pkg.name for pkg in index.values() if pkg.bucket == own_bucket]

    visited: set[str] = set()
    excluded: set[str] = set()
    shared: set[str] = set()
    dep_violations: list[tuple[Path, str, str]] = []
    queue: deque[tuple[str, str | None]] = deque((seed, None) for seed in seeds)

    while queue:
        pkg_name, parent_name = queue.popleft()
        if pkg_name in visited:
            continue
        if any(fnmatch.fnmatchcase(pkg_name, pat) for pat in robot.exclude):
            excluded.add(pkg_name)
            continue
        entry = index.get(pkg_name)
        if entry is None:
            continue

        if entry.bucket == "sim":
            src = f"'{parent_name}' -> " if parent_name else ""
            dep_violations.append(
                (
                    index[parent_name].pkg_xml
                    if parent_name and parent_name in index
                    else entry.pkg_xml,
                    "hw_robot_isolation",
                    (
                        f"Robot '{robot_id}' depends on sim package {src}'{pkg_name}' "
                        f"(src/{entry.bucket}/)."
                    ),
                )
            )
            continue

        if entry.bucket not in allowed_for_robot:
            src = f"'{parent_name}' -> " if parent_name else ""
            dep_violations.append(
                (
                    index[parent_name].pkg_xml
                    if parent_name and parent_name in index
                    else entry.pkg_xml,
                    "hw_robot_isolation",
                    (
                        f"Robot '{robot_id}' (bucket '{own_bucket}') leaked dependency "
                        f"{src}'{pkg_name}' from bucket '{entry.bucket}'."
                    ),
                )
            )
            continue

        visited.add(pkg_name)
        if entry.bucket == "shared":
            shared.add(pkg_name)

        for dep in sorted(parse_package_xml_deps(entry.pkg_xml)):
            if dep in index and dep not in visited:
                queue.append((dep, pkg_name))

    resolved = ResolvedRobotPackages(
        robot_id=robot_id,
        packages=sorted(visited),
        package_paths={name: index[name].pkg_dir for name in sorted(visited)},
        shared_packages=sorted(shared),
        excluded_packages=sorted(excluded),
    )
    return resolved, dep_violations


def audit_robot_isolation(
    workspace_root: Path,
    config: MarionetteConfig,
) -> list[tuple[Path, str, str]]:
    """Return ``(file, rule, message)`` tuples for bucket layout and isolation violations."""
    if not config.robots:
        return []
    index, violations = _index_workspace_packages(workspace_root, config)
    for robot_id in sorted(config.robots):
        _resolved, robot_violations = _resolve_for_robot(robot_id, config, index)
        violations.extend(robot_violations)
    return violations


def resolve_robot_packages(
    robot_id: str,
    config: MarionetteConfig,
    workspace_root: Path,
) -> ResolvedRobotPackages:
    """Resolve strictly isolated packages for ``robot_id`` or raise ``IsolationViolationError``."""
    if robot_id not in config.robots:
        raise KeyError(f"Unknown robot_id {robot_id!r}.")
    index, bucket_violations = _index_workspace_packages(workspace_root, config)
    if bucket_violations:
        raise IsolationViolationError("; ".join(msg for _path, _rule, msg in bucket_violations))
    resolved, dep_violations = _resolve_for_robot(robot_id, config, index)
    if dep_violations:
        raise IsolationViolationError("; ".join(msg for _path, _rule, msg in dep_violations))
    return resolved


__all__ = [
    "IsolationViolationError",
    "ResolvedRobotPackages",
    "audit_robot_isolation",
    "parse_package_xml_deps",
    "resolve_robot_packages",
]
