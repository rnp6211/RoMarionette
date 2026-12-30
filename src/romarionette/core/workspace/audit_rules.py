"""Workspace-level static audit rules (boundaries, SDF collisions, topic drift, anti-cheat)."""

import ast
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from romarionette.core.workspace.audit_ast import AuditViolation, _dotted_name
from romarionette.core.workspace.schema import MarionetteConfig

_SKIP_DIRS = frozenset({"__pycache__", "test", "tests"})
_DEPEND_TAGS = frozenset({"depend", "exec_depend", "build_depend", "buildtool_depend"})
_FORBIDDEN_SIM_DEP_PREFIXES = ("ros_gz_", "gazebo_", "sim_")
_COLLISION_XML_SUFFIXES = frozenset({".sdf", ".urdf", ".xacro"})
_TOPIC_SEARCH_SUFFIXES = frozenset({".py", ".cpp", ".hpp", ".yaml"})
_ROBOT_CHAOS_LEAK_RE = re.compile(r"(chaos|odom_is_slipped|romarionette)", re.IGNORECASE)
_ENV_SNIFF_NAMES = frozenset({"PYTEST", "PYTEST_CURRENT_TEST", "CI", "MOCK", "UNITTEST"})


def audit_package_boundaries(
    workspace_root: Path, config: MarionetteConfig
) -> list[AuditViolation]:
    """Check ROS ``package.xml`` files in forbidden buckets for simulation dependencies."""
    violations: list[AuditViolation] = []
    src_dir = workspace_root / "src"

    for bucket in config.audit.forbid_sim_deps_in:
        bucket_dir = src_dir / bucket
        if not bucket_dir.is_dir():
            continue
        for pkg_xml in sorted(bucket_dir.rglob("package.xml")):
            if not pkg_xml.is_file():
                continue
            try:
                root = ET.parse(pkg_xml).getroot()
            except ET.ParseError as exc:
                violations.append(
                    AuditViolation(
                        file=pkg_xml,
                        line=1,
                        rule="xml-error",
                        message=f"Failed to parse package.xml: {exc}.",
                    )
                )
                continue

            for elem in root.iter():
                tag_name = elem.tag.rsplit("}", 1)[-1]
                if tag_name not in _DEPEND_TAGS:
                    continue
                dep_name = (elem.text or "").strip()
                if dep_name.startswith(_FORBIDDEN_SIM_DEP_PREFIXES):
                    violations.append(
                        AuditViolation(
                            file=pkg_xml,
                            line=1,
                            rule="package-boundary",
                            message=(
                                f"Forbidden sim dependency '{dep_name}' in "
                                f"<{tag_name}> under bucket '{bucket}'."
                            ),
                        )
                    )

    return violations


def _iter_workspace_python_files(src_dir: Path) -> list[Path]:
    """Collect ``.py`` files under ``src_dir`` while skipping cache and test directories."""
    if not src_dir.is_dir():
        return []
    collected: list[Path] = []
    for root, dirnames, filenames in os.walk(src_dir):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS)
        root_path = Path(root)
        for filename in sorted(filenames):
            if filename.endswith(".py"):
                collected.append(root_path / filename)
    return collected


def _xml_local_tag(tag: str) -> str:
    """Strip any XML namespace prefix from ``tag``."""
    return tag.rsplit("}", 1)[-1]


def audit_sdf_collisions(workspace_root: Path) -> list[AuditViolation]:
    """Scan ``.sdf``, ``.urdf``, and ``.xacro`` files under ``src/`` for collision meshes."""
    src_dir = workspace_root / "src"
    if not src_dir.is_dir():
        return []

    violations: list[AuditViolation] = []
    xml_files = sorted(
        p for p in src_dir.rglob("*") if p.is_file() and p.suffix.lower() in _COLLISION_XML_SUFFIXES
    )

    for xml_path in xml_files:
        try:
            root = ET.parse(xml_path).getroot()
        except ET.ParseError as exc:
            violations.append(
                AuditViolation(
                    file=xml_path,
                    line=1,
                    rule="xml-error",
                    message=f"Failed to parse XML file: {exc}.",
                )
            )
            continue

        stack: list[tuple[ET.Element, bool]] = [(root, False)]
        while stack:
            elem, in_collision = stack.pop()
            tag = _xml_local_tag(elem.tag)
            if tag == "mesh" and in_collision:
                violations.append(
                    AuditViolation(
                        file=xml_path,
                        line=1,
                        rule="sdf-collision-mesh",
                        message=(
                            "Collision geometry uses <mesh>; prefer primitive shapes "
                            "(<box>, <cylinder>, <sphere>)."
                        ),
                    )
                )
            next_in_collision = in_collision or (tag == "collision")
            for child in reversed(list(elem)):
                stack.append((child, next_in_collision))

    return violations


def _resolve_package_dirs(src_dir: Path, package_name: str) -> list[Path]:
    """Locate directories under ``src_dir`` belonging to ``package_name``."""
    if not src_dir.is_dir():
        return []

    found: dict[Path, None] = {}
    direct = src_dir / package_name
    if direct.is_dir():
        found[direct] = None

    for pkg_xml in sorted(src_dir.rglob("package.xml")):
        if pkg_xml.is_file() and pkg_xml.parent.name == package_name:
            found[pkg_xml.parent] = None

    if not found and "/" not in package_name and "\\" not in package_name:
        for bucket_child in sorted(src_dir.glob(f"*/{package_name}")):
            if bucket_child.is_dir():
                found[bucket_child] = None

    return list(found)


def _iter_subsystem_topic_files(src_dir: Path, packages: list[str]) -> list[Path]:
    """Collect ``.py``, ``.cpp``, ``.hpp``, and ``.yaml`` files under ``packages``."""
    files: dict[Path, None] = {}
    for pkg in packages:
        for pkg_dir in _resolve_package_dirs(src_dir, pkg):
            for candidate in sorted(pkg_dir.rglob("*")):
                if candidate.is_file() and candidate.suffix.lower() in _TOPIC_SEARCH_SUFFIXES:
                    files[candidate] = None
    return list(files)


def audit_topic_drift(workspace_root: Path, config: MarionetteConfig) -> list[AuditViolation]:
    """Check that subsystem ``inputs`` and ``outputs`` appear in their package source files."""
    if not config.subsystems:
        return []

    src_dir = workspace_root / "src"
    manifest_path = workspace_root / "marionette.yaml"
    violations: list[AuditViolation] = []

    for subsystem_name, subsystem in config.subsystems.items():
        declared_topics = list(dict.fromkeys([*subsystem.inputs, *subsystem.outputs]))
        if not declared_topics:
            continue

        source_files = _iter_subsystem_topic_files(src_dir, subsystem.packages)
        contents = [
            source_file.read_text(encoding="utf-8", errors="replace")
            for source_file in source_files
        ]

        for topic in declared_topics:
            if not topic:
                continue
            if any(topic in text for text in contents):
                continue
            violations.append(
                AuditViolation(
                    file=manifest_path,
                    line=1,
                    rule="topic-drift",
                    message=(
                        f"Declared topic '{topic}' for subsystem '{subsystem_name}' "
                        "not found in package sources."
                    ),
                )
            )

    return violations


def audit_idle_cpu(
    samples: list[object],
    max_idle_cpu_pct: float = 10.0,
) -> list[AuditViolation]:
    """Flag telemetry samples where a node exceeds ``max_idle_cpu_pct`` during IDLE stage."""
    violations: list[AuditViolation] = []
    for sample in samples:
        stage = getattr(sample, "stage", "")
        if str(stage).upper() != "IDLE":
            continue
        sim_time = getattr(sample, "sim_time", 0.0)
        node_cpu_pct = getattr(sample, "node_cpu_pct", {}) or {}
        for node_name, cpu_pct in node_cpu_pct.items():
            if float(cpu_pct) > max_idle_cpu_pct:
                violations.append(
                    AuditViolation(
                        file=Path(f"node:{node_name}"),
                        line=0,
                        rule="idle-cpu-budget",
                        message=(
                            f"Node '{node_name}' used {cpu_pct:.1f}% CPU during IDLE "
                            f"at sim_time={sim_time} (limit {max_idle_cpu_pct:.1f}%)."
                        ),
                    )
                )
    return violations


def _is_in_forbidden_bucket(path: Path, workspace_root: Path, config: MarionetteConfig) -> bool:
    """Return True if ``path`` resides under ``src/<bucket>/`` for a forbidden bucket."""
    if not config.audit.forbid_sim_deps_in:
        return False
    try:
        rel = path.resolve().relative_to((workspace_root / "src").resolve())
    except ValueError:
        return False
    return bool(rel.parts) and rel.parts[0] in config.audit.forbid_sim_deps_in


def _is_silent_pass_body(body: list[ast.stmt]) -> bool:
    """Return True if an exception handler body is strictly ``pass``."""
    return len(body) == 1 and isinstance(body[0], ast.Pass)


def _is_broad_exception_handler(handler: ast.ExceptHandler) -> bool:
    """Return True for bare ``except:`` or ``except Exception:`` / ``BaseException``."""
    if handler.type is None:
        return True
    return isinstance(handler.type, ast.Name) and handler.type.id in {
        "Exception",
        "BaseException",
    }


def audit_test_integrity(
    path: Path,
    workspace_root: Path,
    config: MarionetteConfig,
) -> list[AuditViolation]:
    """Flag chaos leaks in robot buckets, env sniffing, and silent broad except blocks."""
    try:
        source = path.read_text(encoding="utf-8")
    except OSError:
        return []

    violations: list[AuditViolation] = []

    if _is_in_forbidden_bucket(path, workspace_root, config):
        for lineno, line in enumerate(source.splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            match = _ROBOT_CHAOS_LEAK_RE.search(line)
            if match is not None:
                token = match.group(1)
                violations.append(
                    AuditViolation(
                        file=path,
                        line=lineno,
                        rule="no-chaos-leak",
                        message=(
                            f"Robot package code must not reference '{token}' "
                            "(keep robot nodes blind to chaos/test harnesses)."
                        ),
                    )
                )

    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError:
        return violations

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            dotted = _dotted_name(node.func)
            if dotted in {"os.getenv", "os.environ.get"} and node.args:
                arg0 = node.args[0]
                if isinstance(arg0, ast.Constant) and arg0.value in _ENV_SNIFF_NAMES:
                    violations.append(
                        AuditViolation(
                            file=path,
                            line=node.lineno,
                            rule="no-env-sniffing",
                            message=(
                                f"Production code must not branch on test/CI env var "
                                f"'{arg0.value}'."
                            ),
                        )
                    )
        elif isinstance(node, ast.Subscript):
            dotted = _dotted_name(node.value)
            sl = node.slice
            if (
                dotted == "os.environ"
                and isinstance(sl, ast.Constant)
                and sl.value in _ENV_SNIFF_NAMES
            ):
                violations.append(
                    AuditViolation(
                        file=path,
                        line=node.lineno,
                        rule="no-env-sniffing",
                        message=(
                            f"Production code must not branch on test/CI env var '{sl.value}'."
                        ),
                    )
                )
        elif (
            isinstance(node, ast.ExceptHandler)
            and _is_broad_exception_handler(node)
            and _is_silent_pass_body(node.body)
        ):
            violations.append(
                AuditViolation(
                    file=path,
                    line=node.lineno,
                    rule="no-silent-except",
                    message=(
                        "Broad 'except: pass' swallows failures silently; "
                        "handle specific exceptions or re-raise."
                    ),
                )
            )

    return violations


def audit_client_workspace(
    workspace_root: Path,
    client_config: object,
) -> list[AuditViolation]:
    """Audit a Client PWA workspace for generated TS freshness, manifest, and safety hooks."""
    from romarionette.core.workspace.codegen import check_client_generated_freshness

    violations: list[AuditViolation] = []
    lang = getattr(client_config, "language", "python")
    if lang == "typescript":
        manifest_candidates = [
            workspace_root / "public" / "manifest.webmanifest",
            workspace_root / getattr(client_config, "dist_dir", "dist") / "manifest.webmanifest",
        ]
        if not any(p.is_file() for p in manifest_candidates):
            violations.append(
                AuditViolation(
                    file=manifest_candidates[0],
                    line=1,
                    rule="client-manifest-missing",
                    message="PWA manifest.webmanifest is missing from public/ or dist_dir.",
                )
            )

        entry_candidates = [
            workspace_root / "src" / "main.ts",
            workspace_root / getattr(client_config, "dist_dir", "dist") / "app.js",
        ]
        entry_file = next((p for p in entry_candidates if p.is_file()), None)
        if entry_file is not None:
            text = entry_file.read_text(encoding="utf-8", errors="ignore")
            if "visibilitychange" not in text or "blur" not in text:
                violations.append(
                    AuditViolation(
                        file=entry_file,
                        line=1,
                        rule="client-safety-stop-missing",
                        message=(
                            f"Client {entry_file.name} must bind 'blur' and 'visibilitychange' "
                            "to zero velocity."
                        ),
                    )
                )

    try:
        fresh = check_client_generated_freshness(client_config, workspace_root)  # type: ignore[arg-type]
    except (FileNotFoundError, ValueError):
        fresh = False
    if not fresh:
        gen_dir = workspace_root / getattr(client_config, "generated_dir", "src/generated")
        violations.append(
            AuditViolation(
                file=gen_dir / "marionette.contract.json",
                line=1,
                rule="client-codegen-stale",
                message="Generated client contract is missing or stale vs contract_source.",
            )
        )
    return violations


__all__ = [
    "_SKIP_DIRS",
    "_iter_workspace_python_files",
    "audit_client_workspace",
    "audit_idle_cpu",
    "audit_package_boundaries",
    "audit_sdf_collisions",
    "audit_test_integrity",
    "audit_topic_drift",
]
