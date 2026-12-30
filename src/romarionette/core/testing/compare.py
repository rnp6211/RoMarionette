"""Interleaved statistical A/B comparison engine with Student-t 95% confidence intervals."""

from __future__ import annotations

import html
import json
import math
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from romarionette.core.artifacts.evidence import stitch_comparison_video
from romarionette.core.testing.orchestrator import (
    TestRunConfig,
    run_test_session,
    validate_chaos_profile,
)
from romarionette.core.workspace.schema import MarionetteConfig

_T_CRIT_95: dict[int, float] = {
    1: 12.706,
    2: 4.303,
    3: 3.182,
    4: 2.776,
    5: 2.571,
    6: 2.447,
    7: 2.365,
    8: 2.306,
    9: 2.262,
    10: 2.228,
    11: 2.201,
    12: 2.179,
    13: 2.160,
    14: 2.145,
    15: 2.131,
    16: 2.120,
    17: 2.110,
    18: 2.101,
    19: 2.093,
    20: 2.086,
    21: 2.080,
    22: 2.074,
    23: 2.069,
    24: 2.064,
    25: 2.060,
    26: 2.056,
    27: 2.052,
    28: 2.048,
    29: 2.045,
    30: 2.042,
}


def _mean(vals: list[float]) -> float:
    return sum(vals) / len(vals) if vals else 0.0


def _median(vals: list[float]) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    mid = len(s) // 2
    if len(s) % 2 == 1:
        return s[mid]
    return (s[mid - 1] + s[mid]) * 0.5


def _p95(vals: list[float]) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, math.ceil(0.95 * len(s)) - 1))
    return s[idx]


def _variance(vals: list[float], mean_val: float) -> float:
    if len(vals) < 2:
        return 0.0
    return sum((v - mean_val) ** 2 for v in vals) / (len(vals) - 1)


def _t_critical_95(df: int) -> float:
    return _T_CRIT_95.get(df, 1.96)


@dataclass(frozen=True, slots=True)
class MetricSummary:
    """Comparison summary for one metric across baseline and candidate rounds."""

    name: str
    unit: str
    base_mean: float
    base_median: float
    base_p95: float
    cand_mean: float
    cand_median: float
    cand_p95: float
    delta: float
    percent: float
    percent_low: float
    percent_high: float
    ci_available: bool
    regressed: bool
    improved: bool


@dataclass(frozen=True, slots=True)
class StepDiff:
    """Per-step comparison between baseline and candidate means."""

    step_idx: int
    title: str
    base_mean_sim_s: float
    cand_mean_sim_s: float
    delta_sim_s: float
    base_pass: int
    cand_pass: int
    base_exp_failed: int
    cand_exp_failed: int
    changed: bool


@dataclass(frozen=True, slots=True)
class ComparisonReport:
    """Full A/B comparison result persisted to ``comparison.json`` and ``comparison.html``."""

    suite: str
    rounds: int
    completed_rounds: int
    base_label: str
    cand_label: str
    base_passes: int
    cand_passes: int
    verdict: str  # "PASSED" | "IMPROVED" | "REGRESSED" | "UNVERIFIED_CI" | "UNVERIFIED"
    metrics: list[MetricSummary] = field(default_factory=list)
    steps: list[StepDiff] = field(default_factory=list)
    regressions: list[str] = field(default_factory=list)
    improvements: list[str] = field(default_factory=list)
    video_status: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class CompareConfig:
    """Options controlling an interleaved statistical A/B comparison run."""

    base_ref: str | None = None
    cand_ref: str | None = None
    base_config: Path | None = None
    cand_config: Path | None = None
    chaos_a: str | None = None
    chaos_b: str | None = None
    chaos_seed: int | None = None
    rounds: int = 3
    suite: str | None = None
    tier: int | str | None = None
    output_dir: Path | None = None
    allow_dual_diff: bool = False
    render_video: bool = False
    no_slate: bool = False


def normalize_chaos_axis(value: str | None) -> str | None:
    """Normalize ``None``, ``""``, or ``"none"`` (case-insensitive) to ``None``."""
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned or cleaned.lower() == "none":
        return None
    return cleaned


def validate_compare_axes(
    base_code_ref: str | None,
    cand_code_ref: str | None,
    base_config: Path | None,
    cand_config: Path | None,
    chaos_a: str | None = None,
    chaos_b: str | None = None,
    *,
    allow_dual_diff: bool = False,
) -> None:
    """Enforce single-axis bisection unless ``allow_dual_diff`` is explicitly True."""
    code_differs = (base_code_ref or "") != (cand_code_ref or "")
    cfg_differs = (str(base_config) if base_config else "") != (
        str(cand_config) if cand_config else ""
    )
    norm_a = normalize_chaos_axis(chaos_a)
    norm_b = normalize_chaos_axis(chaos_b)
    chaos_differs = norm_a != norm_b
    differing_axes: list[str] = []
    if code_differs:
        differing_axes.append(f"code {base_code_ref!r} vs {cand_code_ref!r}")
    if cfg_differs:
        differing_axes.append(f"config {base_config!r} vs {cand_config!r}")
    if chaos_differs:
        differing_axes.append(f"chaos {norm_a!r} vs {norm_b!r}")
    if len(differing_axes) > 1 and not allow_dual_diff:
        raise ValueError(
            f"dual-axis diff rejected ({' AND '.join(differing_axes)}); "
            "bisect one axis at a time or pass --allow-dual-diff."
        )


def _summarize_metric(
    name: str,
    unit: str,
    base: list[float],
    cand: list[float],
    *,
    higher_is_better: bool = False,
) -> MetricSummary:
    bm = _mean(base)
    cm = _mean(cand)
    delta = cm - bm
    pct = ((delta / abs(bm)) * 100.0) if bm != 0.0 else 0.0

    ci_available = len(base) >= 2 and len(cand) >= 2
    pct_low = 0.0
    pct_high = 0.0
    regressed = False
    improved = False

    if ci_available:
        bv = _variance(base, bm)
        cv = _variance(cand, cm)
        se = math.sqrt(bv / len(base) + cv / len(cand))
        df = len(base) + len(cand) - 2
        margin = _t_critical_95(df) * se
        if bm != 0.0:
            pct_low = ((delta - margin) / abs(bm)) * 100.0
            pct_high = ((delta + margin) / abs(bm)) * 100.0
        else:
            pct_low = delta - margin
            pct_high = delta + margin
        if higher_is_better:
            regressed = pct_high < 0.0
            improved = pct_low > 0.0
        else:
            regressed = pct_low > 0.0
            improved = pct_high < 0.0
    else:
        if name == "errors":
            regressed = delta > 0.0
            improved = delta < 0.0
        elif higher_is_better:
            regressed = pct <= -15.0
            improved = pct >= 15.0
        else:
            regressed = pct >= 15.0
            improved = pct <= -15.0

    return MetricSummary(
        name=name,
        unit=unit,
        base_mean=round(bm, 4),
        base_median=round(_median(base), 4),
        base_p95=round(_p95(base), 4),
        cand_mean=round(cm, 4),
        cand_median=round(_median(cand), 4),
        cand_p95=round(_p95(cand), 4),
        delta=round(delta, 4),
        percent=round(pct, 2),
        percent_low=round(pct_low, 2),
        percent_high=round(pct_high, 2),
        ci_available=ci_available,
        regressed=regressed,
        improved=improved,
    )


def _build_step_diffs(
    base_runs: list[dict[str, Any]],
    cand_runs: list[dict[str, Any]],
) -> list[StepDiff]:
    acc: dict[int, dict[str, Any]] = {}

    def _ensure(idx: int, title: str) -> dict[str, Any]:
        if idx not in acc:
            acc[idx] = {
                "title": title,
                "base_durs": [],
                "cand_durs": [],
                "base_pass": 0,
                "cand_pass": 0,
                "base_exp_failed": 0,
                "cand_exp_failed": 0,
            }
        return acc[idx]

    for run in base_runs:
        for step in run.get("steps", []):
            slot = _ensure(int(step.get("step_idx", 0)), str(step.get("title", "")))
            slot["base_durs"].append(float(step.get("sim_duration_s", 0.0)))
            if step.get("passed"):
                slot["base_pass"] += 1
            slot["base_exp_failed"] += sum(
                1 for e in step.get("expectations", []) if not e.get("passed", True)
            )

    for run in cand_runs:
        for step in run.get("steps", []):
            slot = _ensure(int(step.get("step_idx", 0)), str(step.get("title", "")))
            slot["cand_durs"].append(float(step.get("sim_duration_s", 0.0)))
            if step.get("passed"):
                slot["cand_pass"] += 1
            slot["cand_exp_failed"] += sum(
                1 for e in step.get("expectations", []) if not e.get("passed", True)
            )

    diffs: list[StepDiff] = []
    for idx in sorted(acc):
        slot = acc[idx]
        bm = _mean(slot["base_durs"])
        cm = _mean(slot["cand_durs"])
        delta = cm - bm
        changed = (
            slot["base_pass"] != slot["cand_pass"]
            or slot["base_exp_failed"] != slot["cand_exp_failed"]
            or abs(delta) >= 0.25
        )
        diffs.append(
            StepDiff(
                step_idx=idx,
                title=slot["title"],
                base_mean_sim_s=round(bm, 4),
                cand_mean_sim_s=round(cm, 4),
                delta_sim_s=round(delta, 4),
                base_pass=slot["base_pass"],
                cand_pass=slot["cand_pass"],
                base_exp_failed=slot["base_exp_failed"],
                cand_exp_failed=slot["cand_exp_failed"],
                changed=changed,
            )
        )
    return diffs


def build_comparison_report(
    suite: str,
    base_runs: list[dict[str, Any]],
    cand_runs: list[dict[str, Any]],
    *,
    base_label: str,
    cand_label: str,
    expected_rounds: int | None = None,
    video_status: dict[str, Any] | None = None,
) -> ComparisonReport:
    """Summarize baseline vs candidate runs into a statistical ``ComparisonReport``."""
    completed = min(len(base_runs), len(cand_runs))
    rounds = expected_rounds if expected_rounds is not None else completed

    base_passes = sum(1 for r in base_runs if r.get("passed"))
    cand_passes = sum(1 for r in cand_runs if r.get("passed"))

    metrics = [
        _summarize_metric(
            "sim_time_s",
            "s",
            [float(r.get("sim_time_s", 0.0)) for r in base_runs],
            [float(r.get("sim_time_s", 0.0)) for r in cand_runs],
            higher_is_better=False,
        ),
        _summarize_metric(
            "rtf_mean",
            "x",
            [float(r.get("rtf_mean", 0.0)) for r in base_runs if r.get("rtf_mean") is not None],
            [float(r.get("rtf_mean", 0.0)) for r in cand_runs if r.get("rtf_mean") is not None],
            higher_is_better=True,
        ),
        _summarize_metric(
            "errors",
            "err",
            [float(r.get("errors", 0.0)) for r in base_runs],
            [float(r.get("errors", 0.0)) for r in cand_runs],
            higher_is_better=False,
        ),
    ]

    regressions: list[str] = []
    improvements: list[str] = []
    for m in metrics:
        if m.regressed:
            if m.ci_available:
                regressions.append(
                    f"{m.name}: {m.percent:+.1f}% (95% CI: {m.percent_low:.1f}% to {m.percent_high:.1f}%, "
                    f"{m.base_mean:.3g} -> {m.cand_mean:.3g}{m.unit})"
                )
            else:
                regressions.append(
                    f"{m.name}: {m.delta:+.3g}{m.unit} ({m.base_mean:.3g} -> {m.cand_mean:.3g}{m.unit})"
                )
        elif m.improved:
            improvements.append(
                f"{m.name}: {m.percent:+.1f}% ({m.base_mean:.3g} -> {m.cand_mean:.3g}{m.unit})"
            )

    if cand_passes < base_passes:
        regressions.append(
            f"pass_rate: {base_passes}/{len(base_runs)} -> {cand_passes}/{len(cand_runs)}"
        )

    if completed < rounds:
        verdict = "UNVERIFIED"
    elif regressions:
        verdict = "REGRESSED"
    elif any(not m.ci_available for m in metrics):
        verdict = "UNVERIFIED_CI"
    elif improvements:
        verdict = "IMPROVED"
    else:
        verdict = "PASSED"

    return ComparisonReport(
        suite=suite,
        rounds=rounds,
        completed_rounds=completed,
        base_label=base_label,
        cand_label=cand_label,
        base_passes=base_passes,
        cand_passes=cand_passes,
        verdict=verdict,
        metrics=metrics,
        steps=_build_step_diffs(base_runs, cand_runs),
        regressions=regressions,
        improvements=improvements,
        video_status=video_status,
    )


def _resolve_suite_bundle_dir(bundle_dir: Path, suite: str | None) -> Path:
    """Return ``bundle_dir / suite`` when present so orchestrator wrappers resolve real artifacts."""
    if suite:
        candidate = bundle_dir / suite
        if candidate.is_dir():
            return candidate
    return bundle_dir


def _load_bundle_run_dict(bundle_dir: Path, *, suite: str | None = None) -> dict[str, Any]:
    target_dir = _resolve_suite_bundle_dir(bundle_dir, suite)
    summary_path = target_dir / "summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.is_file() else {}
    exp_path = target_dir / "expectations.json"
    exp = json.loads(exp_path.read_text(encoding="utf-8")) if exp_path.is_file() else {}
    steps_path = target_dir / "steps.json"
    steps = json.loads(steps_path.read_text(encoding="utf-8")) if steps_path.is_file() else []
    prof_path = target_dir / "profiles" / "summary.json"
    prof = json.loads(prof_path.read_text(encoding="utf-8")) if prof_path.is_file() else {}
    exp_summary = exp.get("summary") or {}
    return {
        "suite": summary.get("suite", target_dir.name),
        "passed": bool(summary.get("passed", False)),
        "sim_time_s": float(summary.get("sim_time_s", 0.0)),
        "rtf_mean": prof.get("rtf_mean"),
        "errors": int(exp_summary.get("failed", 0)) + int(exp_summary.get("invariants_failed", 0)),
        "steps": steps if isinstance(steps, list) else [],
    }


def compare_artifact_bundles(
    base_dir: Path,
    cand_dir: Path,
    *,
    output_dir: Path | None = None,
) -> ComparisonReport:
    """Compare two previously saved artifact bundles offline."""
    base_run = _load_bundle_run_dict(base_dir)
    cand_run = _load_bundle_run_dict(cand_dir)
    report = build_comparison_report(
        str(cand_run.get("suite") or base_run.get("suite") or "comparison"),
        [base_run],
        [cand_run],
        base_label=base_dir.name,
        cand_label=cand_dir.name,
        expected_rounds=1,
    )
    if output_dir is not None:
        write_comparison_artifacts(output_dir, report)
    return report


def _create_git_worktree(repo_root: Path, ref: str, dest: Path) -> None:
    proc = subprocess.run(
        ["git", "worktree", "add", "--detach", str(dest), ref],
        cwd=repo_root,
        check=False,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git worktree add {ref!r} failed: {proc.stderr.strip()}")


def _remove_git_worktree(repo_root: Path, dest: Path) -> None:
    subprocess.run(
        ["git", "worktree", "remove", "--force", str(dest)],
        cwd=repo_root,
        check=False,
        capture_output=True,
        text=True,
    )


def _format_compare_label(
    ref: str | None,
    chaos_profile: str | None,
    *,
    default: str,
    chaos_active: bool,
) -> str:
    if not chaos_active:
        return ref or default
    chaos_tag = f"chaos:{chaos_profile}" if chaos_profile is not None else "clean"
    if ref:
        return f"{ref} ({chaos_tag})"
    return chaos_tag


def run_ab_comparison(
    workspace_root: Path,
    config: MarionetteConfig,
    *,
    base_ref: str | None = None,
    cand_ref: str | None = None,
    base_config: Path | None = None,
    cand_config: Path | None = None,
    chaos_a: str | None = None,
    chaos_b: str | None = None,
    chaos_seed: int | None = None,
    rounds: int = 3,
    suite: str | None = None,
    tier: int | str | None = None,
    attach: bool = False,
    backend: str | None = None,
    output_dir: Path | None = None,
    allow_dual_diff: bool = False,
    render_video: bool = False,
    no_slate: bool = False,
    runner: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> ComparisonReport:
    """Execute interleaved baseline vs candidate rounds and write comparison artifacts."""
    if rounds < 1:
        raise ValueError(f"rounds must be >= 1, got {rounds!r}")
    norm_a = normalize_chaos_axis(chaos_a)
    norm_b = normalize_chaos_axis(chaos_b)
    validate_chaos_profile(config, norm_a)
    validate_chaos_profile(config, norm_b)
    validate_compare_axes(
        base_ref,
        cand_ref,
        base_config,
        cand_config,
        norm_a,
        norm_b,
        allow_dual_diff=allow_dual_diff,
    )

    out_root = (
        output_dir or (workspace_root / ".marionette" / "artifacts" / f"compare_{config.project}")
    ).resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    base_runs: list[dict[str, Any]] = []
    cand_runs: list[dict[str, Any]] = []
    last_base_dir: Path | None = None
    last_cand_dir: Path | None = None

    with tempfile.TemporaryDirectory(prefix="marionette_wt_") as tmp:
        tmp_root = Path(tmp)
        base_ws = workspace_root
        cand_ws = workspace_root
        created_wts: list[Path] = []
        try:
            if base_ref:
                wt_base = tmp_root / "base"
                _create_git_worktree(workspace_root, base_ref, wt_base)
                created_wts.append(wt_base)
                base_ws = wt_base
            if cand_ref:
                wt_cand = tmp_root / "cand"
                _create_git_worktree(workspace_root, cand_ref, wt_cand)
                created_wts.append(wt_cand)
                cand_ws = wt_cand

            for r in range(1, rounds + 1):
                b_dir = out_root / "baseline" / f"round-{r}"
                c_dir = out_root / "candidate" / f"round-{r}"
                run_test_session(
                    base_ws,
                    config,
                    TestRunConfig(
                        suite=suite,
                        tier=tier,
                        attach=attach,
                        backend=backend,
                        output_dir=b_dir,
                        git_commit=base_ref or "local",
                        render_media=render_video and r == rounds,
                        chaos_profile=norm_a,
                        chaos_seed=chaos_seed,
                    ),
                    runner=runner,
                )
                base_runs.append(_load_bundle_run_dict(b_dir, suite=suite))
                last_base_dir = b_dir

                run_test_session(
                    cand_ws,
                    config,
                    TestRunConfig(
                        suite=suite,
                        tier=tier,
                        attach=attach,
                        backend=backend,
                        output_dir=c_dir,
                        git_commit=cand_ref or "local",
                        render_media=render_video and r == rounds,
                        chaos_profile=norm_b,
                        chaos_seed=chaos_seed,
                    ),
                    runner=runner,
                )
                cand_runs.append(_load_bundle_run_dict(c_dir, suite=suite))
                last_cand_dir = c_dir
        finally:
            for wt in created_wts:
                _remove_git_worktree(workspace_root, wt)

    chaos_active = norm_a is not None or norm_b is not None
    base_label = _format_compare_label(
        base_ref, norm_a, default="local-base", chaos_active=chaos_active
    )
    cand_label = _format_compare_label(
        cand_ref, norm_b, default="local-cand", chaos_active=chaos_active
    )

    video_status: dict[str, Any] | None = None
    if render_video and last_base_dir and last_cand_dir:
        base_vid_dir = _resolve_suite_bundle_dir(last_base_dir, suite)
        cand_vid_dir = _resolve_suite_bundle_dir(last_cand_dir, suite)
        video_status = stitch_comparison_video(
            cand_vid_dir / "evidence.mp4",
            base_vid_dir / "evidence.mp4",
            slate_title=f"BASELINE ({base_label if chaos_active else (base_ref or 'local')})",
            out_mp4=out_root / "comparison.mp4",
            no_slate=no_slate,
        )

    report = build_comparison_report(
        suite or config.project,
        base_runs,
        cand_runs,
        base_label=base_label,
        cand_label=cand_label,
        expected_rounds=rounds,
        video_status=video_status,
    )
    write_comparison_artifacts(out_root, report)
    return report


def write_comparison_artifacts(output_dir: Path, report: ComparisonReport) -> dict[str, Path]:
    """Write ``comparison.json`` and self-contained ``comparison.html`` into ``output_dir``."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "comparison.json"
    json_path.write_text(json.dumps(asdict(report), indent=2) + "\n", encoding="utf-8")

    badge_col = (
        "#16a34a"
        if report.verdict in {"PASSED", "IMPROVED"}
        else ("#dc2626" if report.verdict == "REGRESSED" else "#d97706")
    )
    metric_rows = "\n".join(
        f"      <tr><td>{html.escape(m.name)}</td><td>{m.base_mean:.3g}{html.escape(m.unit)}</td>"
        f"<td>{m.cand_mean:.3g}{html.escape(m.unit)}</td>"
        f"<td>{m.percent:+.1f}%</td>"
        f"<td>{'[' + f'{m.percent_low:.1f}%, {m.percent_high:.1f}%' + ']' if m.ci_available else 'n/a'}</td>"
        f"<td>{'REGRESSED' if m.regressed else ('IMPROVED' if m.improved else 'OK')}</td></tr>"
        for m in report.metrics
    )
    step_rows = "\n".join(
        f"      <tr><td>{s.step_idx}</td><td>{html.escape(s.title)}</td>"
        f"<td>{s.base_mean_sim_s:.2f}s</td><td>{s.cand_mean_sim_s:.2f}s</td>"
        f"<td>{s.delta_sim_s:+.2f}s</td><td>{'CHANGED' if s.changed else 'OK'}</td></tr>"
        for s in report.steps
    )
    html_text = (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        f"<title>Marionette A/B Comparison — {html.escape(report.suite)}</title>"
        "<style>body{font-family:system-ui,sans-serif;background:#0b1120;color:#e2e8f0;margin:24px}"
        "table{border-collapse:collapse;width:100%;margin:12px 0}"
        "th,td{border:1px solid #334155;padding:8px;text-align:left}th{background:#1e293b}"
        f".badge{{background:{badge_col};color:#fff;padding:3px 10px;border-radius:4px}}</style></head>"
        f"<body><h1>A/B Comparison: {html.escape(report.suite)} "
        f'<span class="badge">{html.escape(report.verdict)}</span></h1>'
        f"<p><strong>Baseline:</strong> {html.escape(report.base_label)} ({report.base_passes}/{report.completed_rounds} pass) | "
        f"<strong>Candidate:</strong> {html.escape(report.cand_label)} ({report.cand_passes}/{report.completed_rounds} pass) | "
        f"<strong>Rounds:</strong> {report.completed_rounds}/{report.rounds}</p>"
        "<h2>Metrics</h2><table><thead><tr><th>Metric</th><th>Base Mean</th><th>Cand Mean</th>"
        f"<th>Delta %</th><th>95% CI</th><th>Status</th></tr></thead><tbody>\n{metric_rows}\n</tbody></table>"
        "<h2>Per-Step Diff</h2><table><thead><tr><th>#</th><th>Step</th><th>Base Sim</th>"
        f"<th>Cand Sim</th><th>Delta</th><th>Status</th></tr></thead><tbody>\n{step_rows}\n</tbody></table>"
        "</body></html>\n"
    )
    html_path = output_dir / "comparison.html"
    html_path.write_text(html_text, encoding="utf-8")
    return {"comparison.json": json_path, "comparison.html": html_path}


__all__ = [
    "CompareConfig",
    "ComparisonReport",
    "MetricSummary",
    "StepDiff",
    "build_comparison_report",
    "compare_artifact_bundles",
    "normalize_chaos_axis",
    "run_ab_comparison",
    "validate_compare_axes",
    "write_comparison_artifacts",
]
