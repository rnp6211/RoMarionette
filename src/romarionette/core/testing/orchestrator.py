"""End-to-end test session orchestrator: execution, artifacts, baselines, and ledger."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from romarionette.core.artifacts.ledger import BaselineDiff, BenchmarkLedger, MetricDiff
from romarionette.core.artifacts.profiler import BudgetBreach
from romarionette.core.artifacts.reporter import (
    RunSummary,
    format_root_cause_card,
    write_artifact_bundle,
)
from romarionette.core.testing.runner import (
    allocate_domain_id,
    detect_changed_packages,
    execute_test_suite,
)
from romarionette.core.workspace.schema import MarionetteConfig


@dataclass(frozen=True, slots=True)
class CaseReport:
    """Structured result for a single executed test suite or test case."""

    full_name: str
    suite: str
    status: str  # "passed" | "failed" | "error" | "skipped"
    sim_time_s: float = 0.0
    wall_time_s: float = 0.0
    attempts: int = 1
    flaky: bool = False
    message: str = ""
    metrics: dict[str, float] = field(default_factory=dict)


def render_junit_xml(suite_name: str, cases: Sequence[CaseReport]) -> str:
    """Render JUnit XML for CI systems using stdlib ElementTree."""
    failures = sum(1 for c in cases if c.status == "failed")
    errors = sum(1 for c in cases if c.status == "error")
    total_time = sum(c.wall_time_s for c in cases)
    root = ET.Element(
        "testsuite",
        name=suite_name,
        tests=str(len(cases)),
        failures=str(failures),
        errors=str(errors),
        time=f"{total_time:.3f}",
    )
    for case in cases:
        tc = ET.SubElement(
            root,
            "testcase",
            classname=case.suite,
            name=case.full_name,
            time=f"{case.wall_time_s:.3f}",
        )
        if case.status in {"failed", "error"}:
            node = ET.SubElement(tc, "failure" if case.status == "failed" else "error")
            node.set("message", case.message or case.status)
            node.text = case.message or case.status
        elif case.status == "skipped":
            ET.SubElement(tc, "skipped")
    return ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"


def parse_junit_xml(path: Path) -> list[CaseReport]:
    """Parse a JUnit XML file into ``CaseReport`` entries."""
    tree = ET.parse(path)
    root = tree.getroot()
    cases: list[CaseReport] = []
    for tc in root.iter("testcase"):
        suite = tc.attrib.get("classname", "default")
        name = tc.attrib.get("name", "unknown")
        wall_time = float(tc.attrib.get("time", "0") or 0.0)
        failure = tc.find("failure")
        error = tc.find("error")
        skipped = tc.find("skipped")
        if failure is not None:
            status = "failed"
            message = failure.attrib.get("message") or (failure.text or "")
        elif error is not None:
            status = "error"
            message = error.attrib.get("message") or (error.text or "")
        elif skipped is not None:
            status = "skipped"
            message = skipped.attrib.get("message") or ""
        else:
            status = "passed"
            message = ""
        cases.append(
            CaseReport(
                full_name=name,
                suite=suite,
                status=status,
                wall_time_s=wall_time,
                message=message,
            )
        )
    return cases


@dataclass(frozen=True, slots=True)
class TestRunConfig:
    """Options controlling an orchestrated Marionette test session."""

    __test__ = False

    suite: str | None = None
    tier: int | str | None = None
    stage: str | None = None
    changed: bool = False
    attach: bool = False
    fail_fast: bool = False
    retries: int = 0
    profile: str | None = None
    compare_only: bool = False
    baseline_path: Path | None = None
    save_baseline_path: Path | None = None
    output_dir: Path | None = None
    domain_id: int | None = None
    dry_run: bool = False
    git_commit: str = "unknown"
    backend: str | None = None
    progress: str = "auto"
    render_media: bool = False
    require_expectations: str | None = None
    chaos_profile: str | None = None
    chaos_seed: int | None = None


def validate_chaos_profile(
    config: MarionetteConfig,
    chaos_profile: str | None,
) -> str | None:
    """Validate that ``chaos_profile`` exists in ``config.chaos.profiles``."""
    if chaos_profile is None:
        return None
    if chaos_profile in config.chaos.profiles:
        return chaos_profile
    available = sorted(config.chaos.profiles)
    avail_str = ", ".join(available) if available else "<none>"
    raise ValueError(f"Unknown chaos profile {chaos_profile!r}. Available profiles: {avail_str}.")


@dataclass(frozen=True, slots=True)
class TestRunOutcome:
    """Summary returned by ``run_test_session()``."""

    __test__ = False

    exit_code: int
    domain_id: int
    cases: list[CaseReport]
    regressions: list[MetricDiff]
    budget_breaches: list[BudgetBreach]
    artifact_dir: Path | None
    root_cause_card: str | None


def _metrics_map(cases: Sequence[CaseReport]) -> dict[str, dict[str, float]]:
    return {case.full_name: dict(case.metrics) for case in cases if case.metrics}


def run_test_session(
    workspace_root: Path,
    config: MarionetteConfig,
    run_cfg: TestRunConfig,
    *,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> TestRunOutcome:
    """Execute configured suites, write forensic bundles, diff baselines, and append ledger."""
    if run_cfg.retries < 0:
        raise ValueError(f"retries must be >= 0, got {run_cfg.retries!r}")
    validate_chaos_profile(config, run_cfg.chaos_profile)

    if run_cfg.domain_id is not None:
        domain_id = run_cfg.domain_id
    elif run_cfg.attach and os.environ.get("ROS_DOMAIN_ID", "").isdigit():
        domain_id = int(os.environ["ROS_DOMAIN_ID"])
    else:
        domain_id = allocate_domain_id(config.project)
    selected_suites = dict(config.test_suites)
    if run_cfg.suite is not None:
        if run_cfg.suite not in selected_suites:
            raise ValueError(f"Unknown test suite {run_cfg.suite!r}.")
        selected_suites = {run_cfg.suite: selected_suites[run_cfg.suite]}

    if run_cfg.changed and selected_suites:
        changed_pkgs = detect_changed_packages(workspace_root, runner=runner)
        selected_suites = {
            name: suite
            for name, suite in selected_suites.items()
            if not suite.packages or any(pkg in changed_pkgs for pkg in suite.packages)
        }

    ordered_suites = sorted(
        selected_suites.items(),
        key=lambda item: (item[1].priority, item[0]),
    )

    if run_cfg.dry_run:
        return TestRunOutcome(
            exit_code=0,
            domain_id=domain_id,
            cases=[],
            regressions=[],
            budget_breaches=[],
            artifact_dir=None,
            root_cause_card=None,
        )

    workspace_root = workspace_root.resolve()
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    raw_artifact_dir = run_cfg.output_dir or (
        workspace_root / ".marionette" / "artifacts" / f"{timestamp}_{config.project}"
    )
    artifact_dir = raw_artifact_dir.resolve()
    manifest_path = (workspace_root / "marionette.yaml").resolve()
    cases: list[CaseReport] = []
    timeline: list[dict[str, object]] = []
    for suite_name, suite_cfg in ordered_suites:
        attempts = 0
        passed = False
        last_msg = ""
        for attempt in range(run_cfg.retries + 1):
            attempts = attempt + 1
            result = execute_test_suite(
                suite_name,
                suite_cfg,
                workspace_root,
                domain_id=domain_id,
                runner=runner,
                manifest_path=manifest_path if manifest_path.is_file() else None,
                backend=run_cfg.backend,
                progress=run_cfg.progress,
                tier=run_cfg.tier,
                stage=run_cfg.stage,
                artifact_dir=artifact_dir / suite_name,
                profile=run_cfg.profile,
                render_media=run_cfg.render_media,
                require_expectations=run_cfg.require_expectations,
                chaos_profile=run_cfg.chaos_profile,
                chaos_seed=run_cfg.chaos_seed,
            )
            timeline.append(
                {
                    "suite": suite_name,
                    "attempt": attempts,
                    "returncode": result.returncode,
                    "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                }
            )
            if result.returncode == 0:
                passed = True
                last_msg = ""
                break
            last_msg = (result.stderr or result.stdout or f"exit {result.returncode}").strip()

        cases.append(
            CaseReport(
                full_name=suite_name,
                suite=suite_name,
                status="passed" if passed else "failed",
                attempts=attempts,
                flaky=(passed and attempts > 1),
                message=last_msg,
            )
        )
        if not passed and run_cfg.fail_fast:
            break

    any_failed = any(c.status in {"failed", "error"} for c in cases)
    summary = RunSummary(
        suite=run_cfg.suite or config.project,
        passed=not any_failed,
        git_commit=run_cfg.git_commit,
        failure_reason=next((c.message for c in cases if c.status != "passed"), None),
        last_transitions=[f"{c.suite}:{c.status}" for c in cases[-5:]],
    )
    write_artifact_bundle(artifact_dir, summary, timeline)
    (artifact_dir / "junit.xml").write_text(
        render_junit_xml(config.project, cases),
        encoding="utf-8",
    )

    candidate_metrics = _metrics_map(cases)
    regressions: list[MetricDiff] = []
    if run_cfg.baseline_path is not None and run_cfg.baseline_path.is_file():
        baseline_payload: dict[str, Any] = json.loads(
            run_cfg.baseline_path.read_text(encoding="utf-8")
        )
        baseline_metrics = baseline_payload.get("metrics", {})
        diffs = BaselineDiff.compare(baseline_metrics, candidate_metrics)
        regressions = [d for d in diffs if d.status == "regressed"]

    if not any_failed and run_cfg.save_baseline_path is not None:
        run_cfg.save_baseline_path.parent.mkdir(parents=True, exist_ok=True)
        run_cfg.save_baseline_path.write_text(
            json.dumps({"project": config.project, "metrics": candidate_metrics}, indent=2) + "\n",
            encoding="utf-8",
        )

    ledger = BenchmarkLedger(workspace_root / ".marionette" / "benchmark_ledger.jsonl")
    ledger.append(
        {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "project": config.project,
            "git_commit": run_cfg.git_commit,
            "domain_id": domain_id,
            "passed": not any_failed,
            "cases": {
                c.full_name: {
                    "status": c.status,
                    "attempts": c.attempts,
                    "flaky": c.flaky,
                }
                for c in cases
            },
        }
    )

    root_cause_card: str | None = None
    if any_failed:
        root_cause_card = format_root_cause_card(summary)

    exit_code = 1 if any_failed else (2 if regressions else 0)
    return TestRunOutcome(
        exit_code=exit_code,
        domain_id=domain_id,
        cases=cases,
        regressions=regressions,
        budget_breaches=[],
        artifact_dir=artifact_dir,
        root_cause_card=root_cause_card,
    )


def compare_baseline_only(summary_path: Path, baseline_path: Path) -> list[MetricDiff]:
    """Compare a candidate summary JSON against a saved baseline JSON without running tests."""
    baseline_payload: dict[str, Any] = json.loads(baseline_path.read_text(encoding="utf-8"))
    candidate_payload: dict[str, Any] = json.loads(summary_path.read_text(encoding="utf-8"))
    diffs = BaselineDiff.compare(
        baseline_payload.get("metrics", {}),
        candidate_payload.get("metrics", {}),
    )
    return [d for d in diffs if d.status == "regressed"]


def format_trend_report(workspace_root: Path, limit: int = 10) -> str:
    """Format recent benchmark ledger entries as a concise text trend summary."""
    ledger_path = workspace_root / ".marionette" / "benchmark_ledger.jsonl"
    if not ledger_path.is_file():
        return "No ledger entries recorded yet."
    records: list[dict[str, Any]] = []
    for raw_line in ledger_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if line:
            records.append(json.loads(line))
    if not records:
        return "No ledger entries recorded yet."
    lines: list[str] = []
    for rec in records[-limit:]:
        ts = rec.get("timestamp_utc", "unknown")
        passed = "PASS" if rec.get("passed") else "FAIL"
        commit = rec.get("git_commit", "unknown")
        lines.append(f"[{ts}] {passed} commit={commit} cases={len(rec.get('cases', {}))}")
    return "\n".join(lines)


__all__ = [
    "CaseReport",
    "TestRunConfig",
    "TestRunOutcome",
    "compare_baseline_only",
    "format_trend_report",
    "parse_junit_xml",
    "render_junit_xml",
    "run_test_session",
    "validate_chaos_profile",
]
