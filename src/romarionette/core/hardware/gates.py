"""Pre-export safety gates enforcing isolation, SSoT freshness, model/calibration SHA-256, and audit."""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from romarionette.core.hardware.isolation import IsolationViolationError, resolve_robot_packages
from romarionette.core.workspace.audit import audit_workspace
from romarionette.core.workspace.codegen import check_generated_freshness
from romarionette.core.workspace.schema import MarionetteConfig

_HASH_CHUNK_SIZE = 65536


class ExportGateError(RuntimeError):
    """Raised when one or more blocking pre-export gates fail."""

    def __init__(self, report: ExportGateReport) -> None:
        self.report = report
        failed = [f"{c.name}: {c.detail}" for c in report.checks if c.blocking and not c.ok]
        super().__init__(
            f"Export blocked for robot {report.robot_id!r} ({len(failed)} failed gate(s)): "
            + "; ".join(failed)
        )


@dataclass(frozen=True, slots=True)
class ExportGateCheck:
    """Single pre-export gate evaluation result."""

    name: str
    ok: bool
    detail: str
    remediation: str = ""
    blocking: bool = True


@dataclass(frozen=True, slots=True)
class ExportGateReport:
    """Aggregated pre-export gate report for a single robot target."""

    robot_id: str
    passed: bool
    checks: list[ExportGateCheck]

    def to_dict(self) -> dict[str, Any]:
        return {
            "robot_id": self.robot_id,
            "passed": self.passed,
            "checks": [asdict(c) for c in self.checks],
        }


def sha256_file(path: Path) -> str:
    """Compute the lowercase hex SHA-256 digest of ``path``."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_HASH_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest().lower()


def verify_model_sha256(model_path: Path, expected_sha256: str) -> bool:
    """Compute the SHA-256 hex digest of ``model_path`` and compare case-insensitively."""
    return sha256_file(model_path) == expected_sha256.strip().lower()


def resolve_calibration_file(
    robot_id: str,
    config: MarionetteConfig,
    workspace_root: Path,
) -> Path | None:
    """Resolve explicit or default calibration YAML for ``robot_id``."""
    robot = config.robots[robot_id]
    if robot.calibration:
        cal_path = workspace_root / robot.calibration
        if not cal_path.is_file():
            raise FileNotFoundError(
                f"Declared calibration file for robot {robot_id!r} not found: {cal_path}"
            )
        return cal_path
    default_cal = workspace_root / "calibrations" / f"{robot_id}.yaml"
    return default_cal if default_cal.is_file() else None


def run_export_gates(
    robot_id: str,
    config: MarionetteConfig,
    workspace_root: Path,
    *,
    skip_audit: bool = False,
) -> ExportGateReport:
    """Run blocking isolation, SSoT, model, calibration, and audit gates for ``robot_id``."""
    if robot_id not in config.robots:
        raise KeyError(f"Unknown robot_id {robot_id!r}.")
    robot = config.robots[robot_id]
    checks: list[ExportGateCheck] = []

    # 1. Strict n-robot package isolation.
    try:
        resolved = resolve_robot_packages(robot_id, config, workspace_root)
    except IsolationViolationError as exc:
        checks.append(
            ExportGateCheck(
                name="isolation_clean",
                ok=False,
                detail=str(exc),
                remediation="Move packages into src/shared/, src/sim/, or the owning robot bucket.",
            )
        )
    else:
        checks.append(
            ExportGateCheck(
                name="isolation_clean",
                ok=True,
                detail=f"Resolved {len(resolved.packages)} isolated package(s): {resolved.packages}.",
            )
        )

    # 2. SSoT generated freshness.
    gen_dir = workspace_root / ".marionette" / "generated"
    if not gen_dir.is_dir():
        checks.append(
            ExportGateCheck(
                name="ssot_fresh",
                ok=False,
                detail="Missing .marionette/generated/ directory.",
                remediation="Run `romarionette sync` before exporting.",
            )
        )
    else:
        fresh = check_generated_freshness(config, workspace_root)
        checks.append(
            ExportGateCheck(
                name="ssot_fresh",
                ok=fresh,
                detail=(
                    "Generated SSoT files match marionette.yaml SHA-256."
                    if fresh
                    else "Generated SSoT files are stale."
                ),
                remediation="" if fresh else "Run `romarionette sync`.",
            )
        )

    # 3. Model SHA-256 integrity.
    model_names = list(robot.models)
    model_issues: list[str] = []
    for model_name in model_names:
        model_cfg = config.models.get(model_name)
        if model_cfg is None:
            model_issues.append(f"{model_name}: not declared under top-level models:")
            continue
        model_path = workspace_root / model_cfg.path
        if not model_path.is_file():
            model_issues.append(f"{model_name}: missing file {model_path}")
            continue
        if not verify_model_sha256(model_path, model_cfg.sha256):
            actual = sha256_file(model_path)
            model_issues.append(
                f"{model_name}: sha256 mismatch (expected {model_cfg.sha256}, got {actual})"
            )
    checks.append(
        ExportGateCheck(
            name="models_verified",
            ok=not model_issues,
            detail=(
                f"Verified {len(model_names)} model artifact(s)."
                if not model_issues
                else "; ".join(model_issues)
            ),
            remediation="" if not model_issues else "Restore model weights or update sha256.",
        )
    )

    # 4. Calibration file verification.
    try:
        cal_path = resolve_calibration_file(robot_id, config, workspace_root)
    except FileNotFoundError as exc:
        checks.append(
            ExportGateCheck(
                name="calibration_verified",
                ok=False,
                detail=str(exc),
                remediation="Create the declared calibration YAML or update robot.calibration.",
            )
        )
    else:
        checks.append(
            ExportGateCheck(
                name="calibration_verified",
                ok=True,
                detail=(
                    f"Calibration verified: {cal_path.name} ({sha256_file(cal_path)[:12]})."
                    if cal_path is not None
                    else "No calibration file declared."
                ),
            )
        )

    # 5. Static audit gate.
    if not skip_audit:
        violations = audit_workspace(workspace_root, config)
        checks.append(
            ExportGateCheck(
                name="static_audit_clean",
                ok=not violations,
                detail=(
                    "Static audit passed with 0 violations."
                    if not violations
                    else "; ".join(f"{v.rule} ({v.file.name}:{v.line})" for v in violations[:5])
                ),
                remediation="" if not violations else "Run `romarionette audit` and fix issues.",
            )
        )

    # 6. Non-blocking udev stability warning.
    unstable_devs = [
        dev.path
        for dev in robot.devices
        if dev.symlink and not (dev.vendor_id and dev.product_id)
    ]
    checks.append(
        ExportGateCheck(
            name="udev_stability",
            ok=not unstable_devs,
            detail=(
                "All symlinked devices use USB vendor_id/product_id matching."
                if not unstable_devs
                else (
                    f"Devices using KERNEL fallback (may shift on reboot): "
                    f"{', '.join(unstable_devs)}."
                )
            ),
            remediation=(
                ""
                if not unstable_devs
                else "Add vendor_id, product_id, and serial to RobotDeviceConfig."
            ),
            blocking=False,
        )
    )

    passed = all(c.ok for c in checks if c.blocking)
    return ExportGateReport(robot_id=robot_id, passed=passed, checks=checks)


__all__ = [
    "ExportGateCheck",
    "ExportGateError",
    "ExportGateReport",
    "resolve_calibration_file",
    "run_export_gates",
    "sha256_file",
    "verify_model_sha256",
]
