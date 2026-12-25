"""Baseline metric regression diffing and append-only benchmark ledger I/O."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

_EPSILON = 1e-12

_DEFAULT_METRIC_THRESHOLDS: dict[str, tuple[bool, float, float]] = {
    "rtf_mean": (True, 0.05, 0.0),
    "sim_time_s": (False, 0.05, 1.5),
}
_FALLBACK_THRESHOLD: tuple[bool, float, float] = (False, 0.15, 0.0)

_NON_METRIC_TOP_KEYS: frozenset[str] = frozenset(
    {
        "commit",
        "domain_id",
        "exit_code",
        "git_commit",
        "metrics",
        "passed",
        "run_id",
        "stage",
        "status",
        "suite",
        "test_name",
        "tests",
        "tier",
        "time",
        "timestamp",
        "ts",
    }
)


@dataclass(frozen=True, slots=True)
class MetricDiff:
    """Comparison outcome for a single metric of a single benchmark test."""

    test_name: str
    metric: str
    baseline: float | None
    candidate: float | None
    delta: float | None
    rel_delta: float | None
    status: str
    reason: str = ""


def _resolve_threshold(
    metric: str,
    thresholds: dict[str, dict[str, float]] | None,
) -> tuple[bool, float, float]:
    """Return ``(higher_is_better, max_rel_regression, min_abs_regression)`` for ``metric``."""
    higher_is_better, max_rel, min_abs = _DEFAULT_METRIC_THRESHOLDS.get(
        metric,
        _FALLBACK_THRESHOLD,
    )
    override = thresholds.get(metric) if thresholds else None
    if not override:
        return higher_is_better, max_rel, min_abs

    if "higher_is_better" in override:
        higher_is_better = bool(override["higher_is_better"])
    elif "lower_is_better" in override:
        higher_is_better = not bool(override["lower_is_better"])
    elif "direction" in override:
        higher_is_better = override["direction"] == "higher_is_better"

    if "max_rel_regression" in override:
        max_rel = float(override["max_rel_regression"])
    if "min_abs_regression" in override:
        min_abs = float(override["min_abs_regression"])

    if max_rel < 0.0:
        raise ValueError(f"max_rel_regression must be >= 0, got {max_rel!r}.")
    if min_abs < 0.0:
        raise ValueError(f"min_abs_regression must be >= 0, got {min_abs!r}.")
    return higher_is_better, max_rel, min_abs


def _compare_metric(
    test_name: str,
    metric: str,
    base_val: float | None,
    cand_val: float | None,
    thresholds: dict[str, dict[str, float]] | None,
) -> MetricDiff:
    """Compare one metric between baseline and candidate and classify its status."""
    if base_val is None and cand_val is not None:
        return MetricDiff(
            test_name=test_name,
            metric=metric,
            baseline=None,
            candidate=float(cand_val),
            delta=None,
            rel_delta=None,
            status="new",
            reason=f"metric '{metric}' added in candidate",
        )

    if base_val is not None and cand_val is None:
        return MetricDiff(
            test_name=test_name,
            metric=metric,
            baseline=float(base_val),
            candidate=None,
            delta=None,
            rel_delta=None,
            status="missing",
            reason=f"metric '{metric}' missing from candidate",
        )

    assert base_val is not None and cand_val is not None
    base_f = float(base_val)
    cand_f = float(cand_val)
    delta = cand_f - base_f
    if base_f == 0.0:
        rel_delta: float | None = 0.0 if delta == 0.0 else None
    else:
        rel_delta = delta / abs(base_f)

    higher_is_better, max_rel, min_abs = _resolve_threshold(metric, thresholds)
    exceeds_abs = abs(delta) > min_abs + _EPSILON
    exceeds_rel = True if rel_delta is None else abs(rel_delta) > max_rel + _EPSILON

    if not (exceeds_abs and exceeds_rel):
        return MetricDiff(
            test_name=test_name,
            metric=metric,
            baseline=base_f,
            candidate=cand_f,
            delta=delta,
            rel_delta=rel_delta,
            status="unchanged",
            reason=f"delta={delta:+.4g} within tolerance",
        )

    is_better = delta > 0.0 if higher_is_better else delta < 0.0
    status = "improved" if is_better else "regressed"
    direction = "higher_is_better" if higher_is_better else "lower_is_better"
    reason = f"{status} by {delta:+.4g} ({direction}, max_rel={max_rel:.2%}, min_abs={min_abs:g})"
    return MetricDiff(
        test_name=test_name,
        metric=metric,
        baseline=base_f,
        candidate=cand_f,
        delta=delta,
        rel_delta=rel_delta,
        status=status,
        reason=reason,
    )


class BaselineDiff:
    """Compare candidate benchmark metrics against a baseline using tolerance gates."""

    @staticmethod
    def compare(
        baseline: dict[str, dict[str, float]],
        candidate: dict[str, dict[str, float]],
        thresholds: dict[str, dict[str, float]] | None = None,
    ) -> list[MetricDiff]:
        """Compare nested ``{test_name: {metric: value}}`` mappings deterministically."""
        diffs: list[MetricDiff] = []
        for test_name in sorted(set(baseline) | set(candidate)):
            base_metrics = baseline.get(test_name, {})
            cand_metrics = candidate.get(test_name, {})
            for metric in sorted(set(base_metrics) | set(cand_metrics)):
                diffs.append(
                    _compare_metric(
                        test_name=test_name,
                        metric=metric,
                        base_val=base_metrics.get(metric),
                        cand_val=cand_metrics.get(metric),
                        thresholds=thresholds,
                    )
                )
        return diffs


def _escape_md_cell(value: object) -> str:
    """Sanitize a cell value for single-line Markdown table rendering."""
    return str(value).replace("\n", " ").replace("|", "\\|")


def _extract_entry_test_name(entry: dict[str, object], fallback_test: str | None) -> str:
    """Resolve the display test name for a ledger entry."""
    for key in ("test_name", "suite"):
        raw = entry.get(key)
        if isinstance(raw, str) and raw.strip():
            return raw
    return fallback_test or "-"


def _extract_entry_status(entry: dict[str, object]) -> str | None:
    """Extract normalized status text from a ledger entry if present."""
    raw_status = entry.get("status")
    if isinstance(raw_status, str) and raw_status.strip():
        return raw_status
    raw_passed = entry.get("passed")
    if isinstance(raw_passed, bool):
        return "passed" if raw_passed else "failed"
    return None


def _extract_entry_metrics(
    entry: dict[str, object],
    test_name: str | None,
) -> dict[str, float]:
    """Collect numeric metric values from ``entry``."""
    metrics: dict[str, float] = {}

    nested_metrics = entry.get("metrics")
    if isinstance(nested_metrics, dict):
        for key, val in nested_metrics.items():
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                metrics[str(key)] = float(val)

    nested_tests = entry.get("tests")
    if test_name is not None and isinstance(nested_tests, dict):
        test_metrics = nested_tests.get(test_name)
        if isinstance(test_metrics, dict):
            for key, val in test_metrics.items():
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    metrics[str(key)] = float(val)

    for key, val in entry.items():
        if key in _NON_METRIC_TOP_KEYS:
            continue
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            metrics.setdefault(str(key), float(val))

    return metrics


def _entry_matches_test(entry: dict[str, object], test_name: str) -> bool:
    """Return True when ``entry`` pertains to ``test_name``."""
    if entry.get("test_name") == test_name or entry.get("suite") == test_name:
        return True
    nested_tests = entry.get("tests")
    return isinstance(nested_tests, dict) and test_name in nested_tests


class BenchmarkLedger:
    """Append-only JSON-lines store and trend summarizer for benchmark runs."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def append(self, entry: dict[str, object]) -> None:
        """Append ``entry`` as one JSON line, creating parent directories if needed."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")

    def read_all(self) -> list[dict[str, object]]:
        """Read all valid JSON object entries, skipping missing files, blanks, or corrupt lines."""
        if not self.path.is_file():
            return []

        entries: list[dict[str, object]] = []
        for raw_line in self.path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                continue
            if isinstance(parsed, dict):
                entries.append(parsed)
        return entries

    def summarize_trend(self, test_name: str | None = None, last_n: int = 10) -> str:
        """Render a Markdown table summarizing the most recent ``last_n`` ledger entries."""
        if last_n < 0:
            raise ValueError(f"last_n must be >= 0, got {last_n!r}.")

        entries = self.read_all()
        if test_name is not None:
            entries = [entry for entry in entries if _entry_matches_test(entry, test_name)]
        selected = entries[-last_n:] if last_n > 0 else []

        if not selected:
            return "| Run | Test |\n| --- | --- |"

        has_timestamp = any(entry.get("timestamp") or entry.get("ts") for entry in selected)
        has_commit = any(entry.get("git_commit") or entry.get("commit") for entry in selected)
        has_status = any(_extract_entry_status(entry) is not None for entry in selected)

        extracted_metrics = [_extract_entry_metrics(entry, test_name) for entry in selected]
        metric_names = sorted({name for item in extracted_metrics for name in item})

        headers = ["Run"]
        if has_timestamp:
            headers.append("Timestamp")
        headers.append("Test")
        if has_commit:
            headers.append("Commit")
        if has_status:
            headers.append("Status")
        headers.extend(metric_names)

        lines = [
            "| " + " | ".join(_escape_md_cell(col) for col in headers) + " |",
            "| " + " | ".join("---" for _ in headers) + " |",
        ]
        for idx, (entry, metrics) in enumerate(zip(selected, extracted_metrics, strict=True), 1):
            row: list[str] = [str(idx)]
            if has_timestamp:
                ts_val = entry.get("timestamp") or entry.get("ts") or "-"
                row.append(_escape_md_cell(ts_val))
            row.append(_escape_md_cell(_extract_entry_test_name(entry, test_name)))
            if has_commit:
                commit_val = entry.get("git_commit") or entry.get("commit") or "-"
                row.append(_escape_md_cell(commit_val))
            if has_status:
                row.append(_escape_md_cell(_extract_entry_status(entry) or "-"))
            for metric in metric_names:
                val = metrics.get(metric)
                row.append("-" if val is None else f"{val:.3f}")
            lines.append("| " + " | ".join(row) + " |")

        return "\n".join(lines)


__all__ = [
    "BaselineDiff",
    "BenchmarkLedger",
    "MetricDiff",
]
