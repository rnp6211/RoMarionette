"""Static AST and ROS package boundary auditing entrypoint."""

import ast
from pathlib import Path

from romarionette.core.workspace.audit_ast import (
    AuditViolation,
    _audit_unthrottled_callback_logs,
    audit_python_file,
)
from romarionette.core.workspace.audit_rules import (
    _iter_workspace_python_files,
    audit_client_workspace,
    audit_idle_cpu,
    audit_package_boundaries,
    audit_sdf_collisions,
    audit_test_integrity,
    audit_topic_drift,
)
from romarionette.core.workspace.schema import MarionetteConfig


def audit_workspace(
    workspace_root: Path,
    config: MarionetteConfig,
    *,
    paths: list[Path] | None = None,
    changed_only: bool = False,
) -> list[AuditViolation]:
    """Audit workspace files, package boundaries, SDF collisions, and topic drift."""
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
    elif changed_only:
        from romarionette.core.testing.runner import detect_changed_packages

        changed_pkgs = set(detect_changed_packages(workspace_root))
        python_files = [
            py_file
            for py_file in _iter_workspace_python_files(workspace_root / "src")
            if any(part in changed_pkgs for part in py_file.parts)
        ]
    else:
        python_files = _iter_workspace_python_files(workspace_root / "src")
        violations.extend(audit_package_boundaries(workspace_root, config))
        violations.extend(audit_sdf_collisions(workspace_root))
        violations.extend(audit_topic_drift(workspace_root, config))
        from romarionette.core.hardware.isolation import audit_robot_isolation

        for file_path, rule, message in audit_robot_isolation(workspace_root, config):
            violations.append(AuditViolation(file=file_path, line=0, rule=rule, message=message))

    for py_file in python_files:
        violations.extend(audit_python_file(py_file, config))
        violations.extend(audit_test_integrity(py_file, workspace_root, config))
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        except (OSError, SyntaxError):
            continue
        violations.extend(_audit_unthrottled_callback_logs(py_file, tree))

    violations.sort(key=lambda v: (str(v.file), v.line, v.rule))
    return violations


__all__ = [
    "AuditViolation",
    "audit_client_workspace",
    "audit_idle_cpu",
    "audit_package_boundaries",
    "audit_python_file",
    "audit_sdf_collisions",
    "audit_test_integrity",
    "audit_topic_drift",
    "audit_workspace",
]
