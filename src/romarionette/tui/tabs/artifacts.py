"""Artifacts tab view-model listing recorded run artifacts and ledger status."""

from __future__ import annotations

from pathlib import Path

TAB_ID = "artifacts"
TAB_TITLE = "Artifacts"
DEFAULT_CLI_COMMAND = "romarionette replay <artifact.mcap>"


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
