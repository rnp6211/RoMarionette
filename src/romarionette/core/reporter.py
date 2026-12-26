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


def _render_html_report(summary: RunSummary, timeline_count: int) -> str:
    """Render an HTML5 summary report with all dynamic values HTML-escaped."""
    status = "PASSED" if summary.passed else "FAILED"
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
    escaped_suite = html.escape(summary.suite, quote=True)
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        f"  <title>Marionette Report - {escaped_suite}</title>\n"
        "</head>\n"
        "<body>\n"
        f"  <h1>Marionette Run Summary: {escaped_suite}</h1>\n"
        "  <table>\n"
        "    <tbody>\n"
        f"{table_rows}\n"
        "    </tbody>\n"
        "  </table>\n"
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
) -> dict[str, Path]:
    """Write self-contained artifact bundle including optional metrics, forensics, and profiles."""
    output_dir.mkdir(parents=True, exist_ok=True)

    summary_payload = asdict(summary)
    if budget_breaches is not None:
        summary_payload["budget_breaches"] = [asdict(b) for b in budget_breaches]
    summary_path = output_dir / "summary.json"
    summary_path.write_text(json.dumps(summary_payload, indent=2) + "\n", encoding="utf-8")

    timeline_path = output_dir / "timeline.jsonl"
    timeline_content = "\n".join(json.dumps(entry) for entry in timeline)
    if timeline_content:
        timeline_content += "\n"
    timeline_path.write_text(timeline_content, encoding="utf-8")

    report_path = output_dir / "report.html"
    report_path.write_text(_render_html_report(summary, len(timeline)), encoding="utf-8")

    artifacts: dict[str, Path] = {
        "summary.json": summary_path,
        "timeline.jsonl": timeline_path,
        "report.html": report_path,
    }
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

    return artifacts


def format_root_cause_card(summary: RunSummary, *, replay_path: str | None = None) -> str:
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
        f"Transitions: {transitions}",
    ]
    if replay_path is not None and replay_path.strip():
        lines.append(f"Replay:      romarionette replay {replay_path.strip()}")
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
    "format_root_cause_card",
    "harvest_anomalies",
    "write_artifact_bundle",
]
