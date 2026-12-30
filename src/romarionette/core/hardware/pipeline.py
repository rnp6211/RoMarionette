"""Continuous 5-stage Sim -> HIL -> Export -> Deploy CI/CD pipeline orchestrator."""

from __future__ import annotations

import html
import json
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from romarionette.core.hardware.deployer import deploy_robots
from romarionette.core.hardware.gates import ExportGateError
from romarionette.core.hardware.packager import write_hardware_export
from romarionette.core.workspace.audit import audit_workspace
from romarionette.core.workspace.codegen import check_generated_freshness, compute_config_sha256
from romarionette.core.workspace.schema import load_workspace_config
from romarionette.core.workspace.workspace import run_doctor

VALID_STAGES = ("preflight", "sim", "hil", "export", "deploy")


@dataclass(frozen=True, slots=True)
class PipelineStageResult:
    """Result record for one pipeline stage."""

    stage: str
    status: Literal["passed", "failed", "skipped"]
    duration_s: float
    detail: str
    artifacts: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PipelineReport:
    """Unified report across all executed Sim -> HIL -> Export -> Deploy stages."""

    project: str
    config_sha256: str
    robots: list[str]
    stages: list[PipelineStageResult]
    passed: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _write_pipeline_outputs(output_dir: Path, report: PipelineReport) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "pipeline_report.json").write_text(
        json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8"
    )
    rows = []
    for st in report.stages:
        color = {"passed": "#34d399", "failed": "#fb7185", "skipped": "#94a3b8"}[st.status]
        rows.append(
            f"<tr><td><strong>{html.escape(st.stage)}</strong></td>"
            f"<td style='color:{color}'>{st.status.upper()}</td>"
            f"<td>{st.duration_s:.2f}s</td>"
            f"<td>{html.escape(st.detail)}</td></tr>"
        )
    doc = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>Marionette Pipeline — {html.escape(report.project)}</title></head>"
        "<body style='font-family:sans-serif;background:#0f172a;color:#e2e8f0;padding:24px'>"
        f"<h1>Marionette Pipeline: {html.escape(report.project)} — "
        f"{'PASSED' if report.passed else 'FAILED'}</h1>"
        f"<p><strong>config_sha256:</strong> <code>{html.escape(report.config_sha256[:16])}</code> | "
        f"<strong>Robots:</strong> {html.escape(', '.join(report.robots))}</p>"
        "<table border='1' cellpadding='8' cellspacing='0' style='border-color:#334155'>"
        "<tr><th>Stage</th><th>Status</th><th>Duration</th><th>Detail</th></tr>"
        + "".join(rows)
        + "</table></body></html>\n"
    )
    (output_dir / "pipeline_report.html").write_text(doc, encoding="utf-8")


def _run_pytest_stage(
    workspace_root: Path,
    manifest_path: Path,
    stage_dir: Path,
    *,
    tier: str | None = None,
    chaos_profile: str | None = None,
    backend: str | None = None,
    cmd_runner: Callable[..., Any] | None = None,
) -> tuple[bool, str]:
    ws_abs = workspace_root.resolve()
    manifest_abs = manifest_path.resolve()
    stage_abs = stage_dir.resolve()
    stage_abs.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        str(ws_abs / "tests"),
        f"--marionette-manifest={manifest_abs}",
        f"--marionette-artifact-dir={stage_abs}",
    ]
    if tier:
        cmd.append(f"--marionette-tier={tier}")
    if chaos_profile:
        cmd.append(f"--marionette-chaos={chaos_profile}")
    if backend:
        cmd.append(f"--marionette-backend={backend}")
    cmd.append("-q")

    runner = cmd_runner if callable(cmd_runner) else subprocess.run
    proc = runner(cmd, cwd=ws_abs, capture_output=True, text=True, check=False)
    rc = getattr(proc, "returncode", 1)
    tail = (str(getattr(proc, "stdout", "") or "") + str(getattr(proc, "stderr", "") or "")).strip()
    summary_line = tail.splitlines()[-1] if tail else f"exit code {rc}"
    return rc == 0, summary_line


def run_hardware_pipeline(
    workspace_root: Path,
    *,
    stages: Sequence[str] = VALID_STAGES,
    robot_ids: Sequence[str] | None = None,
    export_fmt: Literal["bundle", "docker"] = "bundle",
    execute_deploy: bool = False,
    chaos_profile: str | None = None,
    backend: str | None = None,
    output_dir: Path | None = None,
    cmd_runner: Callable[..., Any] | None = None,
) -> PipelineReport:
    """Execute staged Sim -> HIL -> Export -> Deploy pipeline with fail-fast gating."""
    manifest_path = workspace_root / "marionette.yaml"
    config = load_workspace_config(manifest_path)
    config_sha = compute_config_sha256(config)
    selected_robots = list(robot_ids) if robot_ids is not None else sorted(config.robots)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_root = output_dir or (workspace_root / ".marionette" / "artifacts" / f"pipeline_{stamp}")
    out_root.mkdir(parents=True, exist_ok=True)
    export_dir = out_root / "exports"

    results: list[PipelineStageResult] = []
    failed = False

    for stage in stages:
        if stage not in VALID_STAGES:
            raise ValueError(f"Unknown pipeline stage {stage!r}; expected one of {VALID_STAGES}.")
        if failed:
            results.append(
                PipelineStageResult(
                    stage=stage,
                    status="skipped",
                    duration_s=0.0,
                    detail="Skipped because an earlier stage failed.",
                )
            )
            continue

        t0 = time.monotonic()
        if stage == "preflight":
            violations = audit_workspace(workspace_root, config)
            ssot_ok = check_generated_freshness(config, workspace_root)
            doctor_checks = run_doctor(workspace_root, profile="sim")
            bad_doctor = [c.name for c in doctor_checks if not c.ok]
            ok = not violations and ssot_ok and not bad_doctor
            detail_parts = [
                f"audit={len(violations)} violation(s)",
                f"ssot_fresh={ssot_ok}",
                f"doctor_failed={bad_doctor}",
            ]
            results.append(
                PipelineStageResult(
                    stage="preflight",
                    status="passed" if ok else "failed",
                    duration_s=round(time.monotonic() - t0, 3),
                    detail=", ".join(detail_parts),
                )
            )
            failed = not ok

        elif stage == "sim":
            stage_dir = out_root / "sim"
            ok, detail = _run_pytest_stage(
                workspace_root,
                manifest_path,
                stage_dir,
                chaos_profile=chaos_profile,
                backend=backend,
                cmd_runner=cmd_runner,
            )
            results.append(
                PipelineStageResult(
                    stage="sim",
                    status="passed" if ok else "failed",
                    duration_s=round(time.monotonic() - t0, 3),
                    detail=detail,
                    artifacts={"artifact_dir": str(stage_dir)},
                )
            )
            failed = not ok

        elif stage == "hil":
            stage_dir = out_root / "hil"
            ok, detail = _run_pytest_stage(
                workspace_root,
                manifest_path,
                stage_dir,
                tier="hil",
                cmd_runner=cmd_runner,
            )
            results.append(
                PipelineStageResult(
                    stage="hil",
                    status="passed" if ok else "failed",
                    duration_s=round(time.monotonic() - t0, 3),
                    detail=detail,
                    artifacts={"artifact_dir": str(stage_dir)},
                )
            )
            failed = not ok

        elif stage == "export":
            try:
                exported = write_hardware_export(
                    config,
                    export_dir,
                    workspace_root=workspace_root,
                    robot_ids=selected_robots,
                    fmt=export_fmt,
                    verify_gates=True,
                )
            except (ExportGateError, FileNotFoundError, ValueError, KeyError) as exc:
                results.append(
                    PipelineStageResult(
                        stage="export",
                        status="failed",
                        duration_s=round(time.monotonic() - t0, 3),
                        detail=f"EXPORT_GATE_FAILED: {exc}",
                    )
                )
                failed = True
            else:
                arts = {"export_manifest": str(exported["manifest_path"])}
                if "compose_path" in exported:
                    arts["compose"] = str(exported["compose_path"])
                results.append(
                    PipelineStageResult(
                        stage="export",
                        status="passed",
                        duration_s=round(time.monotonic() - t0, 3),
                        detail=(
                            f"Exported {len(selected_robots)} robot(s) ({export_fmt}): "
                            f"{', '.join(selected_robots)}."
                        ),
                        artifacts=arts,
                    )
                )

        elif stage == "deploy":
            try:
                deploy_report = deploy_robots(
                    config,
                    export_dir,
                    workspace_root,
                    robot_ids=selected_robots,
                    dry_run=not execute_deploy,
                    rollback_on_failure=True,
                    cmd_runner=cmd_runner,
                )
            except (FileNotFoundError, ValueError, KeyError) as exc:
                results.append(
                    PipelineStageResult(
                        stage="deploy",
                        status="failed",
                        duration_s=round(time.monotonic() - t0, 3),
                        detail=str(exc),
                    )
                )
                failed = True
            else:
                mode_label = "execute" if execute_deploy else "dry-run"
                results.append(
                    PipelineStageResult(
                        stage="deploy",
                        status="passed" if deploy_report.passed else "failed",
                        duration_s=round(time.monotonic() - t0, 3),
                        detail=(
                            f"Deploy ({mode_label}) for {len(selected_robots)} robot(s): "
                            f"{'PASSED' if deploy_report.passed else 'FAILED'}."
                        ),
                    )
                )
                failed = not deploy_report.passed

    report = PipelineReport(
        project=config.project,
        config_sha256=config_sha,
        robots=selected_robots,
        stages=results,
        passed=not failed,
    )
    _write_pipeline_outputs(out_root, report)
    return report


__all__ = [
    "VALID_STAGES",
    "PipelineReport",
    "PipelineStageResult",
    "run_hardware_pipeline",
]
