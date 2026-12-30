"""Unified physical/hardware debug aggregator and 3-mode physical visual evidence SVG."""

from __future__ import annotations

import html
import json
import math
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from romarionette.core.artifacts.evidence import load_sdf_map_geometry
from romarionette.core.workspace.schema import MarionetteConfig

_ROBOT_COLORS = ("#38bdf8", "#a78bfa", "#34d399", "#fbbf24", "#fb7185", "#f97316")


@dataclass(frozen=True, slots=True)
class HardwareDebugReport:
    """Unified debug report aggregating 1-to-n physical robot runs."""

    project: str
    mode: Literal["live", "offline_merge"]
    robots: dict[str, dict[str, Any]]
    passed: bool
    summary: str
    evidence_svg: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _extract_xy(entry: Any) -> tuple[float, float] | None:
    if isinstance(entry, dict) and "x" in entry and "y" in entry:
        return (float(entry["x"]), float(entry["y"]))
    if isinstance(entry, (list, tuple)) and len(entry) >= 2:
        return (float(entry[0]), float(entry[1]))
    return None


def render_physical_evidence_svg(
    robot_poses: dict[str, Sequence[dict[str, float]]],
    output_path: Path,
    *,
    recorded_map: dict[str, Any] | None = None,
    arena_sdf: Path | None = None,
) -> Path:
    """Render an honest 2D tactical SVG for physical robot trajectories.

    Map modes (in strict honesty order):
      1. ``recorded_map`` with ``points`` -> ``SOURCE: PHYSICAL ODOM/TF + RECORDED MAP``
      2. ``arena_sdf`` explicitly supplied -> ``SOURCE: PHYSICAL ODOM/TF OVER SDF REFERENCE``
      3. Default -> 1 m free-space metric grid, ``SOURCE: PHYSICAL ODOM/TF — NO ARENA OVERLAY``
    """
    width, height, pad = 900, 620, 64
    xs: list[float] = []
    ys: list[float] = []

    for poses in robot_poses.values():
        for p in poses:
            xy = _extract_xy(p)
            if xy is not None:
                xs.append(xy[0])
                ys.append(xy[1])

    map_points: list[tuple[float, float]] = []
    sdf_boxes: list[tuple[float, float, float, float]] = []
    if recorded_map and recorded_map.get("points"):
        for raw_pt in recorded_map["points"]:
            xy = _extract_xy(raw_pt)
            if xy is not None:
                map_points.append(xy)
                xs.append(xy[0])
                ys.append(xy[1])
        mode_badge = "SOURCE: PHYSICAL ODOM/TF + RECORDED MAP"
    elif arena_sdf is not None and arena_sdf.is_file():
        shapes = load_sdf_map_geometry(arena_sdf)
        for shape in shapes:
            cx = float(getattr(shape, "x", 0.0))
            cy = float(getattr(shape, "y", 0.0))
            sx = float(getattr(shape, "width", getattr(shape, "sx", 0.2)))
            sy = float(getattr(shape, "height", getattr(shape, "sy", 0.2)))
            sdf_boxes.append((cx, cy, sx, sy))
            xs.extend([cx - sx / 2.0, cx + sx / 2.0])
            ys.extend([cy - sy / 2.0, cy + sy / 2.0])
        mode_badge = "SOURCE: PHYSICAL ODOM/TF OVER SDF REFERENCE"
    else:
        mode_badge = "SOURCE: PHYSICAL ODOM/TF — NO ARENA OVERLAY"

    if not xs or not ys:
        min_x, max_x, min_y, max_y = -2.0, 2.0, -2.0, 2.0
    else:
        min_x, max_x = min(xs) - 0.5, max(xs) + 0.5
        min_y, max_y = min(ys) - 0.5, max(ys) + 0.5

    span_x = max(1.0, max_x - min_x)
    span_y = max(1.0, max_y - min_y)
    scale = min((width - 2 * pad) / span_x, (height - 2 * pad) / span_y)

    def _to_px(x: float, y: float) -> tuple[float, float]:
        px = pad + (x - min_x) * scale
        py = height - pad - (y - min_y) * scale
        return px, py

    elements: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}">',
        f'<rect width="{width}" height="{height}" fill="#0f172a"/>',
        f'<text x="20" y="28" fill="#e2e8f0" font-family="monospace" font-size="15" font-weight="bold">'
        f"Hardware Evidence Sheet</text>",
        f'<text x="20" y="48" fill="#94a3b8" font-family="monospace" font-size="11">'
        f"{html.escape(mode_badge)}</text>",
    ]

    # 1 m metric grid.
    gx = math.floor(min_x)
    while gx <= math.ceil(max_x):
        x1, y1 = _to_px(gx, min_y)
        x2, y2 = _to_px(gx, max_y)
        elements.append(
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            'stroke="#1e293b" stroke-width="1"/>'
        )
        gx += 1
    gy = math.floor(min_y)
    while gy <= math.ceil(max_y):
        x1, y1 = _to_px(min_x, gy)
        x2, y2 = _to_px(max_x, gy)
        elements.append(
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            'stroke="#1e293b" stroke-width="1"/>'
        )
        gy += 1

    # Explicit SDF reference geometry (only when arena_sdf passed).
    for cx, cy, sx, sy in sdf_boxes:
        x0, y0 = _to_px(cx - sx / 2.0, cy + sy / 2.0)
        elements.append(
            f'<rect x="{x0:.1f}" y="{y0:.1f}" width="{sx * scale:.1f}" '
            f'height="{sy * scale:.1f}" fill="#334155" fill-opacity="0.55" '
            'stroke="#64748b" stroke-width="1.2"/>'
        )

    # Recorded physical /map or LiDAR occupied points.
    for mx, my in map_points:
        px, py = _to_px(mx, my)
        elements.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3" fill="#f8fafc"/>')

    # Robot trajectories and legend.
    for idx, (rid, poses) in enumerate(sorted(robot_poses.items())):
        color = _ROBOT_COLORS[idx % len(_ROBOT_COLORS)]
        pts = [
            f"{_to_px(xy[0], xy[1])[0]:.1f},{_to_px(xy[0], xy[1])[1]:.1f}"
            for p in poses
            if (xy := _extract_xy(p)) is not None
        ]
        if pts:
            elements.append(
                f'<polyline fill="none" stroke="{color}" stroke-width="2.5" '
                f'points="{" ".join(pts)}"/>'
            )
            last_xy = _extract_xy(poses[-1])
            if last_xy is not None:
                lx, ly = _to_px(last_xy[0], last_xy[1])
                elements.append(
                    f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="5.5" fill="{color}"/>'
                )
        elements.append(
            f'<text x="{width - 190}" y="{28 + idx * 18}" fill="{color}" '
            f'font-family="monospace" font-size="12">{html.escape(rid)} ({len(poses)} pts)</text>'
        )

    elements.append("</svg>\n")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(elements), encoding="utf-8")
    return output_path


def _write_debug_outputs(
    output_dir: Path,
    report: HardwareDebugReport,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "hw_debug_report.json").write_text(
        json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8"
    )
    rows = []
    for rid, info in sorted(report.robots.items()):
        status = "PASSED" if info.get("passed") else "FAILED"
        cats = ", ".join(info.get("categories", [])) or "-"
        reason = info.get("failure_reason") or ""
        rows.append(
            f"<tr><td>{html.escape(rid)}</td><td>{status}</td>"
            f"<td>{html.escape(cats)}</td><td>{html.escape(str(reason))}</td></tr>"
        )
    svg_embed = (
        f'<div style="margin-top:16px"><img src="hw_evidence_sheet.svg" '
        f'style="max-width:100%;border:1px solid #334155"/></div>'
        if report.evidence_svg
        else ""
    )
    html_doc = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>Hardware Debug Report — {html.escape(report.project)}</title></head>"
        "<body style='font-family:sans-serif;background:#0f172a;color:#e2e8f0;padding:24px'>"
        f"<h1>Hardware Debug Report: {html.escape(report.project)}</h1>"
        f"<p><strong>Mode:</strong> {html.escape(report.mode)} | "
        f"<strong>Overall:</strong> {'PASSED' if report.passed else 'FAILED'}</p>"
        f"<p>{html.escape(report.summary)}</p>"
        "<table border='1' cellpadding='8' cellspacing='0' style='border-color:#334155'>"
        "<tr><th>Robot</th><th>Status</th><th>Categories</th><th>Detail</th></tr>"
        + "".join(rows)
        + "</table>"
        + svg_embed
        + "</body></html>\n"
    )
    (output_dir / "hw_debug_report.html").write_text(html_doc, encoding="utf-8")


def merge_robot_bundles(
    bundle_dirs: Sequence[Path],
    output_dir: Path,
    *,
    project: str = "unknown",
    arena_sdf: Path | None = None,
) -> HardwareDebugReport:
    """Merge post-run per-robot artifact bundles into one unified debug report offline."""
    robots: dict[str, dict[str, Any]] = {}
    all_poses: dict[str, list[dict[str, float]]] = {}
    recorded_map: dict[str, Any] | None = None

    for bdir in bundle_dirs:
        if not bdir.is_dir():
            continue
        summary_path = bdir / "summary.json"
        diag_path = bdir / "diagnosis.json"
        forensics_path = bdir / "forensics.json"
        map_path = bdir / "recorded_map.json"

        summary = (
            json.loads(summary_path.read_text(encoding="utf-8"))
            if summary_path.is_file()
            else {}
        )
        diag = (
            json.loads(diag_path.read_text(encoding="utf-8")) if diag_path.is_file() else {}
        )
        suite_name = str(summary.get("suite") or bdir.name)
        rid = suite_name.split(":", 1)[1] if ":" in suite_name else bdir.name
        passed = bool(summary.get("passed", diag.get("status") == "PASSED"))
        robots[rid] = {
            "source_dir": str(bdir),
            "passed": passed,
            "categories": list(diag.get("categories", [])),
            "failure_reason": diag.get("failure_reason"),
            "is_loopback": summary.get("is_loopback"),
        }

        if forensics_path.is_file():
            forensics = json.loads(forensics_path.read_text(encoding="utf-8"))
            if isinstance(forensics, dict):
                for key, entry in forensics.items():
                    if isinstance(entry, dict) and entry.get("pose_history"):
                        all_poses[str(key)] = list(entry["pose_history"])

        if recorded_map is None and map_path.is_file():
            recorded_map = json.loads(map_path.read_text(encoding="utf-8"))

    evidence_svg: str | None = None
    if all_poses:
        svg_path = render_physical_evidence_svg(
            all_poses,
            output_dir / "hw_evidence_sheet.svg",
            recorded_map=recorded_map,
            arena_sdf=arena_sdf,
        )
        evidence_svg = svg_path.name

    overall_passed = bool(robots) and all(bool(r.get("passed")) for r in robots.values())
    passed_count = sum(1 for r in robots.values() if r.get("passed"))
    report = HardwareDebugReport(
        project=project,
        mode="offline_merge",
        robots=robots,
        passed=overall_passed,
        summary=f"Merged {len(robots)} robot bundle(s): {passed_count}/{len(robots)} passed.",
        evidence_svg=evidence_svg,
    )
    _write_debug_outputs(output_dir, report)
    return report


def _default_http_get(url: str) -> dict[str, Any]:
    with urllib.request.urlopen(url, timeout=2.0) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8"))


def collect_hardware_debug_report(
    config: MarionetteConfig,
    output_dir: Path,
    *,
    robot_ids: Sequence[str] | None = None,
    http_getter: Callable[[str], dict[str, Any]] | None = None,
    arena_sdf: Path | None = None,
) -> HardwareDebugReport:
    """Poll live on-robot Marionette agents and aggregate into a unified debug report."""
    selected = list(robot_ids) if robot_ids is not None else sorted(config.robots)
    getter = http_getter if callable(http_getter) else _default_http_get
    robots: dict[str, dict[str, Any]] = {}
    all_poses: dict[str, list[dict[str, float]]] = {}

    for rid in selected:
        robot = config.robots[rid]
        raw_host = (robot.host or "127.0.0.1").split("@")[-1]
        url = f"http://{raw_host}:{robot.agent_port}/health"
        try:
            health = getter(url)
        except Exception as exc:  # noqa: BLE001
            robots[rid] = {
                "url": url,
                "passed": False,
                "categories": ["AGENT_UNREACHABLE"],
                "failure_reason": str(exc),
            }
        else:
            ok = bool(health.get("ok", True))
            robots[rid] = {
                "url": url,
                "passed": ok,
                "categories": ["HEALTHY"] if ok else ["AGENT_UNHEALTHY"],
                "failure_reason": health.get("error"),
                "health": health,
            }
            if isinstance(health.get("pose_history"), list) and health["pose_history"]:
                all_poses[rid] = list(health["pose_history"])

    evidence_svg: str | None = None
    if all_poses:
        svg_path = render_physical_evidence_svg(
            all_poses,
            output_dir / "hw_evidence_sheet.svg",
            arena_sdf=arena_sdf,
        )
        evidence_svg = svg_path.name

    overall_passed = bool(robots) and all(bool(r.get("passed")) for r in robots.values())
    passed_count = sum(1 for r in robots.values() if r.get("passed"))
    report = HardwareDebugReport(
        project=config.project,
        mode="live",
        robots=robots,
        passed=overall_passed,
        summary=f"Polled {len(robots)} robot agent(s): {passed_count}/{len(robots)} healthy.",
        evidence_svg=evidence_svg,
    )
    _write_debug_outputs(output_dir, report)
    return report


__all__ = [
    "HardwareDebugReport",
    "collect_hardware_debug_report",
    "merge_robot_bundles",
    "render_physical_evidence_svg",
]
