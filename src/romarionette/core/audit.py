"""Static AST and ROS package boundary auditing for Marionette workspaces."""

import ast
import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from romarionette.core.schema import MarionetteConfig

_SKIP_DIRS = frozenset({"__pycache__", "test", "tests"})
_DEPEND_TAGS = frozenset({"depend", "exec_depend", "build_depend", "buildtool_depend"})
_FORBIDDEN_SIM_DEP_PREFIXES = ("ros_gz_", "gazebo_", "sim_")


@dataclass(frozen=True, slots=True)
class AuditViolation:
    """A single static audit or package boundary violation."""

    file: Path
    line: int
    rule: str
    message: str

    def format(self) -> str:
        """Return a standard compiler-style diagnostic string."""
        return f"{self.file}:{self.line}: [{self.rule}] {self.message}"


def _matches_forbidden_package(imported: str, forbidden: list[str]) -> str | None:
    """Return the matching forbidden package prefix if ``imported`` matches one."""
    for pkg in forbidden:
        normalized = pkg.strip()
        if not normalized:
            continue
        if imported == normalized or imported.startswith(f"{normalized}."):
            return normalized
    return None


def _dotted_name(node: ast.AST) -> str | None:
    """Reconstruct a dotted attribute name such as ``datetime.datetime`` if static."""
    parts: list[str] = []
    current: ast.AST = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if isinstance(current, ast.Name):
        parts.append(current.id)
        return ".".join(reversed(parts))
    return None


class _PythonAuditVisitor(ast.NodeVisitor):
    """AST visitor detecting wall-clock calls and forbidden runtime imports."""

    def __init__(
        self,
        path: Path,
        *,
        forbid_wall_timers: bool,
        forbidden_runtime_imports: list[str],
    ) -> None:
        self.path = path
        self.forbid_wall_timers = forbid_wall_timers
        self.forbidden_runtime_imports = forbidden_runtime_imports
        self.violations: list[AuditViolation] = []
        self._module_aliases: dict[str, str] = {}
        self._symbol_aliases: dict[str, str] = {}

    def _add(self, line: int, rule: str, message: str) -> None:
        self.violations.append(
            AuditViolation(file=self.path, line=line, rule=rule, message=message)
        )

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            local_name = alias.asname or alias.name.split(".", 1)[0]
            if alias.name in {"time", "datetime"}:
                self._module_aliases[local_name] = alias.name
            matched = _matches_forbidden_package(alias.name, self.forbidden_runtime_imports)
            if matched is not None:
                self._add(
                    node.lineno,
                    "forbidden-import",
                    f"Forbidden runtime import '{alias.name}' (matches '{matched}').",
                )
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.level == 0 and node.module is not None:
            for alias in node.names:
                local_name = alias.asname or alias.name
                self._symbol_aliases[local_name] = f"{node.module}.{alias.name}"
            matched = _matches_forbidden_package(node.module, self.forbidden_runtime_imports)
            if matched is not None:
                self._add(
                    node.lineno,
                    "forbidden-import",
                    f"Forbidden runtime import from '{node.module}' (matches '{matched}').",
                )
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        if self.forbid_wall_timers:
            self._check_wall_clock_call(node)
        self.generic_visit(node)

    def _check_wall_clock_call(self, node: ast.Call) -> None:
        func = node.func
        if isinstance(func, ast.Attribute):
            if func.attr == "create_wall_timer":
                self._add(
                    node.lineno,
                    "wall-clock/sleep",
                    "Forbidden wall-timer call '*.create_wall_timer()'; use sim-time timers.",
                )
                return

            dotted_target = _dotted_name(func.value)
            if func.attr == "sleep" and dotted_target is not None:
                resolved_target = self._module_aliases.get(dotted_target, dotted_target)
                if resolved_target == "time":
                    self._add(
                        node.lineno,
                        "wall-clock/sleep",
                        "Forbidden wall-clock call 'time.sleep()'; use /clock sim-time.",
                    )
                    return

            if func.attr == "now" and dotted_target is not None:
                resolved_target = self._symbol_aliases.get(
                    dotted_target, self._module_aliases.get(dotted_target, dotted_target)
                )
                if resolved_target in {"datetime", "datetime.datetime"}:
                    self._add(
                        node.lineno,
                        "wall-clock/sleep",
                        "Forbidden wall-clock call 'datetime.now()'; use /clock sim-time.",
                    )
                    return

        elif isinstance(func, ast.Name):
            resolved_symbol = self._symbol_aliases.get(func.id)
            if resolved_symbol == "time.sleep":
                self._add(
                    node.lineno,
                    "wall-clock/sleep",
                    "Forbidden wall-clock call 'time.sleep()'; use /clock sim-time.",
                )


def audit_python_file(path: Path, config: MarionetteConfig) -> list[AuditViolation]:
    """Audit a single Python source file using AST inspection."""
    source = path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        line = exc.lineno if exc.lineno is not None and exc.lineno >= 1 else 1
        return [
            AuditViolation(
                file=path,
                line=line,
                rule="syntax-error",
                message=f"Could not parse Python file: {exc.msg}.",
            )
        ]

    visitor = _PythonAuditVisitor(
        path,
        forbid_wall_timers=config.audit.forbid_wall_timers,
        forbidden_runtime_imports=config.audit.forbidden_imports.get("runtime", []),
    )
    visitor.visit(tree)
    return visitor.violations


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


def audit_workspace(
    workspace_root: Path,
    config: MarionetteConfig,
    *,
    paths: list[Path] | None = None,
) -> list[AuditViolation]:
    """Audit workspace Python files and (when ``paths`` is ``None``) package boundaries."""
    violations: list[AuditViolation] = []

    if paths is not None:
        python_files: list[Path] = []
        for raw_path in paths:
            candidate = (
                raw_path
                if raw_path.is_absolute() or raw_path.exists()
                else workspace_root / raw_path
            )
            if candidate.suffix == ".py" and candidate.is_file():
                python_files.append(candidate)
    else:
        python_files = _iter_workspace_python_files(workspace_root / "src")
        violations.extend(audit_package_boundaries(workspace_root, config))

    for py_file in python_files:
        violations.extend(audit_python_file(py_file, config))

    violations.sort(key=lambda v: (str(v.file), v.line, v.rule))
    return violations


__all__ = [
    "AuditViolation",
    "audit_package_boundaries",
    "audit_python_file",
    "audit_workspace",
]
