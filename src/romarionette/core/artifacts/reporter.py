"""Artifact bundle reporting, terminal root-cause cards, and anomaly harvesting."""

from __future__ import annotations

import csv
import hashlib
import html
import json
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from romarionette.core.artifacts.evidence import (
    EvidenceRecorder,
    render_evidence_sheet_svg,
)
from romarionette.core.testing.expectations import _extract_log_sim_time

_HASH_CHUNK_SIZE = 65536


@dataclass(frozen=True, slots=True)
class RunSummary:
    """Immutable summary of a verification run for reporting and diagnostics."""

    suite: str
    passed: bool
    git_commit: str
    model_sha256: str | None = None
    sim_time_s: float = 0.0
    failure_reason: str | None = None
    last_transitions: list[str] = field(default_factory=list)


def _sha256_file(path: Path) -> str:
    """Compute the lowercase hex SHA-256 digest of ``path``."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_HASH_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def diagnose_run(
    summary: RunSummary,
    timeline: list[dict[str, object]],
    *,
    sim_logs: str | None = None,
    budget_breaches: list[Any] | None = None,
    forensics: dict[str, object] | None = None,
    expectations: dict[str, Any] | None = None,
    bringup_grace_sim_s: float = 3.0,
    chaos_info: dict[str, Any] | None = None,
) -> dict[str, object]:
    """Classify run health and correlate evidence for fast failure triage."""
    reason = summary.failure_reason or ""
    bringup_warnings: list[str] = []
    warn_lines: list[str] = []
    for line in (sim_logs or "").splitlines():
        if not any(tag in line for tag in ("[WARN]", "[ERROR]", "[FATAL]")):
            continue
        log_t = _extract_log_sim_time(line)
        if log_t is not None and log_t < bringup_grace_sim_s and "[FATAL]" not in line:
            bringup_warnings.append(line)
        else:
            warn_lines.append(line)

    exp_items = list((expectations or {}).get("expectations", []))
    inv_items = list((expectations or {}).get("invariants", []))
    has_exp = (expectations or {}).get("has_expectations")

    categories: list[str] = []
    if not summary.passed:
        lower = reason.lower()
        if any(not item.get("passed", True) for item in exp_items):
            categories.append("EXPECTATION_FAILED")
        if any(not item.get("passed", True) for item in inv_items):
            categories.append("INVARIANT_VIOLATION")
        if "timed out waiting for topic" in lower:
            categories.append("TOPIC_MISSING")
        if "stalled" in lower:
            categories.append("CLOCK_STALL")
        if "drift" in lower:
            categories.append("DRIFT_EXCEEDED")
        if "xy error" in lower or "converg" in lower:
            categories.append("POSE_CONVERGENCE")
        if "hil" in lower and ("deadline" in lower or "latency" in lower or "missed" in lower):
            categories.append("HIL_DEADLINE_MISSED")
        if "config_sha256" in lower and "mismatch" in lower:
            categories.append("HIL_CONFIG_MISMATCH")
        if (
            "missing symlink" in lower
            or "missing video device" in lower
            or "/dev/marionette_" in lower
        ):
            categories.append("HW_DEVICE_MISSING")
        if "export blocked" in lower or "export gate" in lower:
            categories.append("EXPORT_GATE_FAILED")
        if budget_breaches:
            categories.append("BUDGET_BREACH")
        if any("[FATAL]" in line or "[ERROR]" in line for line in warn_lines):
            categories.append("ROS_LOG_ERROR")
        if not categories:
            categories.append("ASSERTION_FAILURE")
    else:
        categories.append("HEALTHY")
        if expectations is not None and has_exp is False:
            categories.append("ZERO_EXPECTATIONS")

    result: dict[str, object] = {
        "status": "PASSED" if summary.passed else "FAILED",
        "categories": categories,
        "failure_reason": summary.failure_reason,
        "budget_breaches": [asdict(b) for b in (budget_breaches or [])],
        "bringup_warnings": bringup_warnings[-25:],
        "ros_log_warnings_errors": warn_lines[-25:],
        "last_transitions": [str(e.get("message", "")) for e in timeline[-10:]],
        "tests_with_forensics": sorted((forensics or {}).keys()),
    }
    if chaos_info is not None:
        events_fired = int(chaos_info.get("events_fired", 0))
        result["chaos_profile"] = chaos_info.get("profile")
        result["chaos_seed"] = chaos_info.get("seed")
        result["events_fired"] = events_fired
        result["zero_chaos_warning"] = bool(chaos_info.get("zero_chaos_warning", events_fired == 0))
    return result


def _render_html_report(
    summary: RunSummary,
    timeline_count: int,
    *,
    diagnosis: dict[str, object] | None = None,
    cases: list[dict[str, object]] | None = None,
    expectations: dict[str, Any] | None = None,
    has_evidence_svg: bool = False,
) -> str:
    """Render a self-contained HTML5 dashboard with all dynamic values escaped."""
    status = "PASSED" if summary.passed else "FAILED"
    badge_color = "#16a34a" if summary.passed else "#dc2626"
    transitions_text = " -> ".join(summary.last_transitions) if summary.last_transitions else "-"
    rows: list[tuple[str, str]] = [
        ("Suite", summary.suite),
        ("Status", status),
        ("Git Commit", summary.git_commit),
        ("Model SHA-256", summary.model_sha256 or "-"),
        ("Sim Time (s)", f"{summary.sim_time_s:.3f}"),
        ("Failure Reason", summary.failure_reason or "-"),
        ("Last Transitions", transitions_text),
        ("Timeline Events", str(timeline_count)),
    ]
    table_rows = "\n".join(
        f"      <tr><th>{html.escape(label, quote=True)}</th>"
        f"<td>{html.escape(value, quote=True)}</td></tr>"
        for label, value in rows
    )
    diag_cats = ", ".join((diagnosis or {}).get("categories", [])) or status
    cases_html = ""
    if cases:
        body = "\n".join(
            f"      <tr><td>{html.escape(str(c.get('full_name', '')), quote=True)}</td>"
            f"<td>{html.escape(str(c.get('status', '')), quote=True)}</td>"
            f"<td>{float(c.get('sim_time_s', 0.0)):.2f}s</td>"
            f"<td>{float(c.get('wall_time_s', 0.0)):.2f}s</td></tr>"
            for c in cases
        )
        cases_html = (
            "  <h2>Per-Test Results</h2>\n"
            "  <table><thead><tr><th>Test</th><th>Status</th><th>Sim</th><th>Wall</th></tr></thead>\n"
            f"  <tbody>\n{body}\n  </tbody></table>\n"
        )
    exp_html = ""
    exp_items = list((expectations or {}).get("expectations", [])) + list(
        (expectations or {}).get("invariants", [])
    )
    if exp_items:
        exp_body = "\n".join(
            f"      <tr><td>{html.escape(str(e.get('name', '')), quote=True)}</td>"
            f"<td>{'PASS' if e.get('passed') else 'FAIL'}</td>"
            f"<td>{html.escape(str(e.get('expected', '')), quote=True)}</td>"
            f"<td>{html.escape(str(e.get('actual', '')), quote=True)}</td>"
            f"<td>{float(e.get('sim_time_s', 0.0)):.2f}s</td></tr>"
            for e in exp_items
        )
        exp_html = (
            "  <h2>Expectations vs Reality</h2>\n"
            "  <table><thead><tr><th>Check</th><th>Status</th><th>Expected</th><th>Actual</th><th>Sim Time</th></tr></thead>\n"
            f"  <tbody>\n{exp_body}\n  </tbody></table>\n"
        )
    evidence_html = ""
    if has_evidence_svg:
        evidence_html = (
            "  <h2>Visual Evidence Sheet</h2>\n"
            '  <img src="evidence_sheet.svg" alt="Evidence sheet">\n'
        )
    escaped_suite = html.escape(summary.suite, quote=True)
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        f"  <title>Marionette Report - {escaped_suite}</title>\n"
        "  <style>"
        "body{font-family:system-ui,sans-serif;background:#0b1120;color:#e2e8f0;margin:24px}"
        "table{border-collapse:collapse;width:100%;margin:12px 0}"
        "th,td{border:1px solid #334155;padding:8px;text-align:left}"
        "th{background:#1e293b}a{color:#38bdf8}"
        f".badge{{background:{badge_color};color:#fff;padding:3px 10px;border-radius:4px}}"
        "img{max-width:100%;margin:8px 0;border-radius:6px}"
        "</style>\n"
        "</head>\n"
        "<body>\n"
        f'  <h1>Marionette Run Summary: {escaped_suite} <span class="badge">{status}</span></h1>\n'
        f"  <p><strong>Diagnosis:</strong> {html.escape(diag_cats, quote=True)}</p>\n"
        "  <p><strong>Artifacts:</strong> "
        '<a href="diagnosis.json">diagnosis.json</a> | '
        '<a href="expectations.json">expectations.json</a> | '
        '<a href="steps.json">steps.json</a> | '
        '<a href="evidence_sheet.svg">evidence_sheet.svg</a> | '
        '<a href="forensics.json">forensics.json</a> | '
        '<a href="metrics.json">metrics.json</a> | '
        '<a href="rosout.log">rosout.log</a> | '
        '<a href="sim.log">sim.log</a> | '
        '<a href="profiles/telemetry.csv">telemetry.csv</a> | '
        '<a href="profiles/heap_summary.json">heap_summary.json</a> | '
        '<a href="profiles/cpu_profile.txt">cpu_profile.txt</a></p>\n'
        "  <table>\n"
        "    <tbody>\n"
        f"{table_rows}\n"
        "    </tbody>\n"
        "  </table>\n"
        f"{exp_html}"
        f"{cases_html}"
        f"{evidence_html}"
        "  <h2>Profiling &amp; Flamegraphs</h2>\n"
        '  <img src="profiles/rss_cpu_timeline.svg" alt="RSS and RTF timeline">\n'
        '  <img src="profiles/cpu_flamegraph.svg" alt="CPU flamegraph">\n'
        "</body>\n"
        "</html>\n"
    )


def _write_telemetry_profiles(output_dir: Path, telemetry: list[Any]) -> dict[str, Path]:
    """Write ``profiles/telemetry.csv`` and ``profiles/summary.json``."""
    profiles_dir = output_dir / "profiles"
    profiles_dir.mkdir(parents=True, exist_ok=True)
    csv_path = profiles_dir / "telemetry.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["sim_time", "wall_time", "stage", "rtf", "rss_mb", "topic_hz"])
        for sample in telemetry:
            rss_mb = sample.node_rss_mb.get("pytest", "") if sample.node_rss_mb else ""
            hz_str = json.dumps(sample.node_hz, sort_keys=True) if sample.node_hz else "{}"
            writer.writerow(
                [
                    f"{sample.sim_time:.4f}",
                    f"{sample.wall_time:.4f}",
                    sample.stage,
                    f"{sample.rtf:.4f}" if sample.rtf is not None else "",
                    f"{rss_mb:.2f}" if isinstance(rss_mb, (int, float)) else "",
                    hz_str,
                ]
            )

    rtf_vals = [s.rtf for s in telemetry if s.rtf is not None]
    rss_vals = [v for s in telemetry for v in s.node_rss_mb.values()]
    summary_data: dict[str, object] = {
        "sample_count": len(telemetry),
        "rtf_min": min(rtf_vals) if rtf_vals else None,
        "rtf_mean": (sum(rtf_vals) / len(rtf_vals)) if rtf_vals else None,
        "peak_rss_mb": max(rss_vals) if rss_vals else None,
    }
    summary_path = profiles_dir / "summary.json"
    summary_path.write_text(json.dumps(summary_data, indent=2) + "\n", encoding="utf-8")
    return {
        "profiles/telemetry.csv": csv_path,
        "profiles/summary.json": summary_path,
    }


def write_artifact_bundle(
    output_dir: Path,
    summary: RunSummary,
    timeline: list[dict[str, object]],
    perception: dict[str, object] | None = None,
    *,
    metrics: dict[str, object] | None = None,
    forensics: dict[str, object] | None = None,
    telemetry: list[Any] | None = None,
    budget_breaches: list[Any] | None = None,
    sim_logs: str | None = None,
    cases: list[dict[str, object]] | None = None,
    heap_summary: dict[str, object] | None = None,
    cpu_profile_text: str | None = None,
    cpu_flamegraph_svg: str | None = None,
    rss_cpu_timeline_svg: str | None = None,
    expectations: dict[str, Any] | None = None,
    steps: list[dict[str, Any]] | None = None,
    evidence_frames: list[Any] | None = None,
    map_shapes: list[Any] | None = None,
    evidence_max_tiles: int = 16,
    bringup_grace_sim_s: float = 3.0,
    chaos_info: dict[str, Any] | None = None,
) -> dict[str, Path]:
    """Write self-contained artifact bundle including logs, diagnosis, expectations, and evidence."""
    output_dir.mkdir(parents=True, exist_ok=True)

    summary_payload = asdict(summary)
    if budget_breaches is not None:
        summary_payload["budget_breaches"] = [asdict(b) for b in budget_breaches]
    if expectations is not None:
        summary_payload["expectations_summary"] = expectations.get("summary", {})
    summary_path = output_dir / "summary.json"
    summary_path.write_text(json.dumps(summary_payload, indent=2) + "\n", encoding="utf-8")

    timeline_path = output_dir / "timeline.jsonl"
    timeline_content = "\n".join(json.dumps(entry) for entry in timeline)
    if timeline_content:
        timeline_content += "\n"
    timeline_path.write_text(timeline_content, encoding="utf-8")

    diagnosis = diagnose_run(
        summary,
        timeline,
        sim_logs=sim_logs,
        budget_breaches=budget_breaches,
        forensics=forensics,
        expectations=expectations,
        bringup_grace_sim_s=bringup_grace_sim_s,
        chaos_info=chaos_info,
    )
    diagnosis_path = output_dir / "diagnosis.json"
    diagnosis_path.write_text(json.dumps(diagnosis, indent=2) + "\n", encoding="utf-8")

    has_evidence_svg = bool(evidence_frames)
    report_path = output_dir / "report.html"
    report_path.write_text(
        _render_html_report(
            summary,
            len(timeline),
            diagnosis=diagnosis,
            cases=cases,
            expectations=expectations,
            has_evidence_svg=has_evidence_svg,
        ),
        encoding="utf-8",
    )

    artifacts: dict[str, Path] = {
        "summary.json": summary_path,
        "timeline.jsonl": timeline_path,
        "diagnosis.json": diagnosis_path,
        "report.html": report_path,
    }
    if expectations is not None:
        exp_path = output_dir / "expectations.json"
        exp_path.write_text(json.dumps(expectations, indent=2) + "\n", encoding="utf-8")
        artifacts["expectations.json"] = exp_path
    if steps is not None:
        steps_path = output_dir / "steps.json"
        steps_path.write_text(json.dumps(steps, indent=2) + "\n", encoding="utf-8")
        artifacts["steps.json"] = steps_path
    if chaos_info is not None:
        events_fired = int(chaos_info.get("events_fired", 0))
        chaos_payload: dict[str, Any] = {
            "profile": chaos_info.get("profile"),
            "seed": chaos_info.get("seed"),
            "events_fired": events_fired,
            "zero_chaos_warning": bool(chaos_info.get("zero_chaos_warning", events_fired == 0)),
            "counts": dict(chaos_info.get("counts") or {}),
            "backend_info": dict(chaos_info.get("backend_info") or {}),
            "events": list(chaos_info.get("events") or []),
        }
        chaos_path = output_dir / "chaos_events.json"
        chaos_path.write_text(json.dumps(chaos_payload, indent=2) + "\n", encoding="utf-8")
        artifacts["chaos_events.json"] = chaos_path
    if evidence_frames:
        svg_text = render_evidence_sheet_svg(
            list(evidence_frames),
            suite=summary.suite,
            git_commit=summary.git_commit,
            map_shapes=map_shapes,
            max_tiles=evidence_max_tiles,
        )
        svg_path = output_dir / "evidence_sheet.svg"
        svg_path.write_text(svg_text, encoding="utf-8")
        artifacts["evidence_sheet.svg"] = svg_path
        recorder = EvidenceRecorder(map_shapes=list(map_shapes) if map_shapes else None)
        recorder.frames = list(evidence_frames)
        artifacts["raw_frames/frames_meta.json"] = recorder.write_meta(output_dir)
    if sim_logs is not None:
        rosout_path = output_dir / "rosout.log"
        rosout_path.write_text(
            sim_logs + ("\n" if sim_logs and not sim_logs.endswith("\n") else ""), encoding="utf-8"
        )
        artifacts["rosout.log"] = rosout_path
    if perception is not None:
        perception_path = output_dir / "perception_eval.json"
        perception_path.write_text(json.dumps(perception, indent=2) + "\n", encoding="utf-8")
        artifacts["perception_eval.json"] = perception_path
    if metrics is not None:
        metrics_path = output_dir / "metrics.json"
        metrics_path.write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
        artifacts["metrics.json"] = metrics_path
    if forensics is not None:
        forensics_path = output_dir / "forensics.json"
        forensics_path.write_text(json.dumps(forensics, indent=2) + "\n", encoding="utf-8")
        artifacts["forensics.json"] = forensics_path
    if telemetry:
        artifacts.update(_write_telemetry_profiles(output_dir, telemetry))
    if (
        heap_summary is not None
        or cpu_profile_text is not None
        or cpu_flamegraph_svg is not None
        or rss_cpu_timeline_svg is not None
    ):
        profiles_dir = output_dir / "profiles"
        profiles_dir.mkdir(parents=True, exist_ok=True)
        if heap_summary is not None:
            p = profiles_dir / "heap_summary.json"
            p.write_text(json.dumps(heap_summary, indent=2) + "\n", encoding="utf-8")
            artifacts["profiles/heap_summary.json"] = p
        if cpu_profile_text is not None:
            p = profiles_dir / "cpu_profile.txt"
            p.write_text(cpu_profile_text, encoding="utf-8")
            artifacts["profiles/cpu_profile.txt"] = p
        if cpu_flamegraph_svg is not None:
            p = profiles_dir / "cpu_flamegraph.svg"
            p.write_text(cpu_flamegraph_svg, encoding="utf-8")
            artifacts["profiles/cpu_flamegraph.svg"] = p
        if rss_cpu_timeline_svg is not None:
            p = profiles_dir / "rss_cpu_timeline.svg"
            p.write_text(rss_cpu_timeline_svg, encoding="utf-8")
            artifacts["profiles/rss_cpu_timeline.svg"] = p

    return artifacts


def format_root_cause_card(
    summary: RunSummary,
    *,
    replay_path: str | Path | None = None,
    failed_expectation: Any | None = None,
    chaos_info: dict[str, Any] | None = None,
) -> str:
    """Render a concise terminal Root-Cause Card for a verification run."""
    status = "PASSED" if summary.passed else "FAILED"
    reason = summary.failure_reason or "none"
    transitions = " -> ".join(summary.last_transitions) if summary.last_transitions else "none"
    lines = [
        f"=== Root-Cause Card [{status}] ===",
        f"Suite:       {summary.suite}",
        f"Status:      {status}",
        f"Commit:      {summary.git_commit}",
        f"Sim Time:    {summary.sim_time_s:.3f}s",
        f"Reason:      {reason}",
    ]
    if failed_expectation is not None:
        lines.append(
            f"Check:       {failed_expectation.name} (step {failed_expectation.step_idx}: {failed_expectation.step_title})"
        )
        lines.append(f"EXPECTED:    {failed_expectation.expected}")
        lines.append(f"ACTUAL:      {failed_expectation.actual}")
        if getattr(failed_expectation, "delta", None) is not None:
            unit = getattr(failed_expectation, "unit", "")
            lines.append(f"DELTA:       {failed_expectation.delta:.4f}{unit}")
    if chaos_info is not None:
        c_profile = chaos_info.get("profile") or "unknown"
        c_seed = chaos_info.get("seed")
        c_events = int(chaos_info.get("events_fired", 0))
        lines.append(f"Chaos: {c_profile} (seed={c_seed}, events={c_events})")
    lines.append(f"Transitions: {transitions}")
    if replay_path is not None and str(replay_path).strip():
        lines.append(f"Replay:      romarionette replay {str(replay_path).strip()}")
    return "\n".join(lines)


def _unique_dest_path(dest_dir: Path, src: Path, digest: str) -> Path:
    """Choose a non-colliding destination path inside ``dest_dir``."""
    candidate = dest_dir / src.name
    if not candidate.exists():
        return candidate

    suffix = f"_{digest[:8]}"
    numbered = dest_dir / f"{src.stem}{suffix}{src.suffix}"
    if not numbered.exists():
        return numbered

    counter = 1
    while True:
        alt = dest_dir / f"{src.stem}{suffix}_{counter}{src.suffix}"
        if not alt.exists():
            return alt
        counter += 1


def harvest_anomalies(artifact_dir: Path, dest_dir: Path) -> list[Path]:
    """Copy unique files from ``artifact_dir / 'snapshots'`` to ``dest_dir`` by SHA-256."""
    snapshots_dir = artifact_dir / "snapshots"
    if not snapshots_dir.is_dir():
        return []

    dest_dir.mkdir(parents=True, exist_ok=True)
    seen_hashes = {_sha256_file(path) for path in dest_dir.iterdir() if path.is_file()}

    copied: list[Path] = []
    source_files = sorted(
        (path for path in snapshots_dir.rglob("*") if path.is_file()),
        key=lambda path: path.relative_to(snapshots_dir).as_posix(),
    )
    for src in source_files:
        digest = _sha256_file(src)
        if digest in seen_hashes:
            continue
        dest_path = _unique_dest_path(dest_dir, src, digest)
        shutil.copy2(src, dest_path)
        seen_hashes.add(digest)
        copied.append(dest_path)

    return copied


__all__ = [
    "RunSummary",
    "diagnose_run",
    "format_root_cause_card",
    "harvest_anomalies",
    "write_artifact_bundle",
]
