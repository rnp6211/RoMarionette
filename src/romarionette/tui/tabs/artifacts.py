"""Artifacts tab view-model listing recorded run artifacts, timeline, and perception."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from romarionette.core.artifacts.recorder import RecordedEvent, load_recorded_events

TAB_ID = "artifacts"
TAB_TITLE = "Artifacts"
DEFAULT_CLI_COMMAND = "romarionette replay <artifact.mcap>"


@dataclass(frozen=True, slots=True)
class ArtifactRunItem:
    """Summary entry for a single run directory under ``.marionette/artifacts/``."""

    name: str
    path: Path
    passed: bool | None
    suite: str
    has_recording: bool


@dataclass(frozen=True, slots=True)
class ArtifactDetail:
    """Detailed view of a selected artifact bundle."""

    run: ArtifactRunItem
    summary_text: str
    timeline: list[RecordedEvent]
    perception_rows: list[tuple[str, int, int, int, float, float, int]]
    replay_command: str


def list_artifact_runs(workspace_root: Path) -> list[ArtifactRunItem]:
    """Return discovered artifact run directories sorted newest first."""
    artifacts_dir = workspace_root / ".marionette" / "artifacts"
    if not artifacts_dir.is_dir():
        return []
    runs: list[ArtifactRunItem] = []
    for child in sorted(artifacts_dir.iterdir(), reverse=True):
        if not child.is_dir():
            continue
        passed: bool | None = None
        suite = child.name
        summary_path = child / "summary.json"
        if summary_path.is_file():
            try:
                data: dict[str, Any] = json.loads(summary_path.read_text(encoding="utf-8"))
                if isinstance(data.get("passed"), bool):
                    passed = data["passed"]
                if isinstance(data.get("suite"), str):
                    suite = data["suite"]
            except (OSError, ValueError):
                pass
        has_rec = (child / "failure_clip.mcap").is_file() or (
            child / "failure_clip.jsonl"
        ).is_file()
        runs.append(
            ArtifactRunItem(
                name=child.name,
                path=child,
                passed=passed,
                suite=suite,
                has_recording=has_rec,
            )
        )
    return runs


def filter_timeline_events(
    events: list[RecordedEvent],
    *,
    query: str = "",
) -> list[RecordedEvent]:
    """Filter timeline events case-insensitively by topic or JSON payload text."""
    needle = query.strip().lower()
    if not needle:
        return list(events)
    return [
        ev
        for ev in events
        if needle in ev.topic.lower() or needle in json.dumps(ev.payload).lower()
    ]


def load_artifact_detail(run_dir: Path) -> ArtifactDetail:
    """Load summary, timeline, perception table, and replay CLI command safely."""
    summary_text = "No summary.json found."
    passed: bool | None = None
    suite = run_dir.name
    summary_path = run_dir / "summary.json"
    if summary_path.is_file():
        try:
            raw = summary_path.read_text(encoding="utf-8")
            data: dict[str, Any] = json.loads(raw)
            passed = data.get("passed") if isinstance(data.get("passed"), bool) else None
            suite = str(data.get("suite", run_dir.name))
            summary_text = json.dumps(data, indent=2)
        except (OSError, ValueError):
            summary_text = "Unreadable or invalid summary.json."

    timeline: list[RecordedEvent] = []
    timeline_path = run_dir / "timeline.jsonl"
    if timeline_path.is_file():
        try:
            timeline = load_recorded_events(timeline_path)
        except (OSError, ValueError, KeyError, TypeError):
            timeline = []

    perception_rows: list[tuple[str, int, int, int, float, float, int]] = []
    perc_path = run_dir / "perception_eval.json"
    if perc_path.is_file():
        try:
            perc_data: dict[str, Any] = json.loads(perc_path.read_text(encoding="utf-8"))
            for cls_name, metrics in sorted(perc_data.items()):
                if isinstance(metrics, dict):
                    perception_rows.append(
                        (
                            str(cls_name),
                            int(metrics.get("tp", 0)),
                            int(metrics.get("fp", 0)),
                            int(metrics.get("fn", 0)),
                            float(metrics.get("precision", 0.0)),
                            float(metrics.get("recall", 0.0)),
                            int(metrics.get("id_switches", 0)),
                        )
                    )
        except (OSError, ValueError, TypeError):
            pass

    rec_mcap = run_dir / "failure_clip.mcap"
    rec_jsonl = run_dir / "failure_clip.jsonl"
    has_recording = rec_mcap.is_file() or rec_jsonl.is_file()
    if rec_mcap.is_file():
        replay_command = f"romarionette replay {rec_mcap}"
    elif rec_jsonl.is_file():
        replay_command = f"romarionette replay {rec_jsonl}"
    else:
        replay_command = DEFAULT_CLI_COMMAND

    run_item = ArtifactRunItem(
        name=run_dir.name,
        path=run_dir,
        passed=passed,
        suite=suite,
        has_recording=has_recording,
    )
    return ArtifactDetail(
        run=run_item,
        summary_text=summary_text,
        timeline=timeline,
        perception_rows=perception_rows,
        replay_command=replay_command,
    )


def build_summary(workspace_root: Path) -> str:
    """Render discovered artifacts under ``.marionette/artifacts``."""
    artifacts_dir = workspace_root / ".marionette" / "artifacts"
    ledger_path = workspace_root / ".marionette" / "benchmark_ledger.jsonl"

    lines = [f"Artifacts directory: {artifacts_dir}"]
    if artifacts_dir.is_dir():
        files = sorted(
            path.relative_to(artifacts_dir).as_posix()
            for path in artifacts_dir.rglob("*")
            if path.is_file()
        )
        if files:
            lines.append(f"Recorded files ({len(files)}):")
            lines.extend(f"  - {rel_path}" for rel_path in files)
        else:
            lines.append("No artifact files recorded yet.")
    else:
        lines.append("No artifact directory found yet.")

    if ledger_path.is_file():
        entry_count = sum(
            1 for line in ledger_path.read_text(encoding="utf-8").splitlines() if line.strip()
        )
        lines.append(f"Benchmark ledger entries: {entry_count}")

    return "\n".join(lines)


def read_bundle_preview(run_dir: Path, filename: str) -> str:
    """Read a JSON or text artifact file from ``run_dir`` safely for preview."""
    target = run_dir / filename
    if not target.is_file():
        return f"{filename} not found in {run_dir.name}."
    try:
        raw = target.read_text(encoding="utf-8", errors="replace")
        if filename.endswith(".json"):
            return json.dumps(json.loads(raw), indent=2)
        return raw
    except (OSError, ValueError) as exc:
        return f"Unable to read {filename}: {exc}"


def run_harvest_action(workspace_root: Path, run_dir: Path) -> str:
    """Harvest unique anomaly snapshots from ``run_dir`` into ``.marionette/harvest``."""
    from romarionette.core.artifacts.reporter import harvest_anomalies

    dest = workspace_root / ".marionette" / "harvest"
    copied = harvest_anomalies(run_dir, dest)
    if not copied:
        return f"No new anomaly snapshots in {run_dir.name}."
    return f"Harvested {len(copied)} snapshot(s) to {dest}:\n" + "\n".join(str(p) for p in copied)


def run_replay_action(run_dir: Path, *, limit: int = 20) -> str:
    """Replay recorded events from ``failure_clip.mcap``/``.jsonl`` or ``timeline.jsonl``."""
    from romarionette.core.artifacts.recorder import load_mcap_events

    for candidate in ("failure_clip.mcap", "failure_clip.jsonl", "timeline.jsonl"):
        rec = run_dir / candidate
        if rec.is_file():
            events = load_mcap_events(rec)
            return "\n".join(
                f"[{ev.sim_time:.3f}] {ev.topic} {json.dumps(ev.payload)}" for ev in events[:limit]
            )
    return f"No replayable recording found in {run_dir.name}."
