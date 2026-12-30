"""Interleaved statistical A/B comparison runner and offline bundle comparer."""

from __future__ import annotations

import json
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from romarionette.core.artifacts.evidence import stitch_comparison_video
from romarionette.core.testing.compare_stats import (
    CompareConfig,
    ComparisonReport,
    MetricSummary,
    StepDiff,
    build_comparison_report,
    normalize_chaos_axis,
    validate_compare_axes,
    write_comparison_artifacts,
)
from romarionette.core.testing.orchestrator import (
    TestRunConfig,
    run_test_session,
    validate_chaos_profile,
)
from romarionette.core.workspace.schema import MarionetteConfig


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
