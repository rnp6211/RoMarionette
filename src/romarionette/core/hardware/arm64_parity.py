"""Real Docker buildx cross-architecture (e.g. linux/arm64 Jetson/RPi) parity verification."""

from __future__ import annotations

import html
import json
import subprocess
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from romarionette.core.workspace.codegen import compute_config_sha256
from romarionette.core.workspace.schema import MarionetteConfig

_EXPECTED_UNAME = {
    "arm64": "aarch64",
    "amd64": "x86_64",
    "x86_64": "x86_64",
}

_DISCLOSURE_TEXT = (
    "Verified via Docker buildx QEMU userspace emulation (real target-arch container build, "
    "colcon build, ros2 pkg list overlay isolation, model SHA-256, DDS XML, and udev rules). "
    "Does NOT emulate Jetson JetPack CUDA/TensorRT GPU drivers or physical USB/MCU hardware."
)


@dataclass(frozen=True, slots=True)
class ArchParityResult:
    """Build and in-container smoke parity result for a single robot target."""

    robot_id: str
    board: str
    target_arch: str
    platform: str
    image_tag: str
    passed: bool
    uname_m: str | None
    expected_packages: list[str]
    installed_packages: list[str]
    leaked_packages: list[str]
    models_verified: bool
    config_header_present: bool
    udev_present: bool
    dds_present: bool
    image_size_mb: float | None
    duration_s: float
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class ArchParityReport:
    """Aggregated cross-architecture Docker parity report across 1-to-n robots."""

    project: str
    config_sha256: str
    robots: dict[str, ArchParityResult]
    passed: bool
    disclosure: str = _DISCLOSURE_TEXT

    def to_dict(self) -> dict[str, Any]:
        return {
            "project": self.project,
            "config_sha256": self.config_sha256,
            "passed": self.passed,
            "disclosure": self.disclosure,
            "robots": {rid: res.to_dict() for rid, res in sorted(self.robots.items())},
        }


def _smoke_script(robot_id: str, ros_distro: str) -> str:
    return (
        f"set -e; "
        f"source /opt/ros/{ros_distro}/setup.bash; "
        f"source /opt/marionette/install/setup.bash; "
        f"python3 - <<'PY'\n"
        f"import hashlib, json, pathlib, platform, subprocess\n"
        f"manifest = json.loads(pathlib.Path('/opt/marionette/marionette-manifest.json').read_text())\n"
        f"pkg_out = subprocess.check_output(['bash', '-lc', 'source /opt/ros/{ros_distro}/setup.bash && source /opt/marionette/install/setup.bash && ros2 pkg list'], text=True)\n"
        f"installed = sorted({{l.strip() for l in pkg_out.splitlines() if l.strip()}})\n"
        f"models_ok = True\n"
        f"for meta in manifest.get('models', {{}}).values():\n"
        f"    p = pathlib.Path('/opt/marionette') / meta['path']\n"
        f"    if not p.is_file() or hashlib.sha256(p.read_bytes()).hexdigest().lower() != meta['sha256'].lower():\n"
        f"        models_ok = False\n"
        f"dds_file = manifest.get('dds', {{}}).get('filename')\n"
        f"dds_ok = (pathlib.Path('/opt/marionette/dds') / dds_file).is_file() if dds_file else False\n"
        f"print(json.dumps({{\n"
        f"    'uname_m': platform.machine(),\n"
        f"    'installed_packages': installed,\n"
        f"    'models_verified': models_ok,\n"
        f"    'config_header_present': pathlib.Path('/opt/marionette/generated/marionette_config.h').is_file(),\n"
        f"    'udev_present': pathlib.Path('/etc/udev/rules.d/99-marionette-{robot_id}.rules').is_file(),\n"
        f"    'dds_present': dds_ok,\n"
        f"}}))\n"
        f"PY"
    )


def _write_parity_outputs(output_dir: Path, report: ArchParityReport) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "arch_parity_report.json").write_text(
        json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8"
    )
    rows: list[str] = []
    for rid, res in sorted(report.robots.items()):
        color = "#34d399" if res.passed else "#fb7185"
        size_txt = f"{res.image_size_mb:.1f} MB" if res.image_size_mb is not None else "-"
        rows.append(
            f"<tr><td><strong>{html.escape(rid)}</strong></td>"
            f"<td>{html.escape(res.board)}</td>"
            f"<td>{html.escape(res.platform)} ({html.escape(res.uname_m or '?')})</td>"
            f"<td style='color:{color}'>{'PASSED' if res.passed else 'FAILED'}</td>"
            f"<td>{size_txt}</td>"
            f"<td>{html.escape(', '.join(res.expected_packages))}</td>"
            f"<td>{html.escape(res.error or 'ok')}</td></tr>"
        )
    doc = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>ARM64 Parity Report — {html.escape(report.project)}</title></head>"
        "<body style='font-family:sans-serif;background:#0f172a;color:#e2e8f0;padding:24px'>"
        f"<h1>Cross-Arch Parity Report: {html.escape(report.project)} — "
        f"{'PASSED' if report.passed else 'FAILED'}</h1>"
        f"<p><strong>config_sha256:</strong> <code>{html.escape(report.config_sha256[:16])}</code></p>"
        f"<p style='color:#94a3b8'>{html.escape(report.disclosure)}</p>"
        "<table border='1' cellpadding='8' cellspacing='0' style='border-color:#334155'>"
        "<tr><th>Robot</th><th>Board</th><th>Platform (uname -m)</th><th>Status</th>"
        "<th>Image Size</th><th>Expected Packages</th><th>Detail</th></tr>"
        + "".join(rows)
        + "</table></body></html>\n"
    )
    (output_dir / "arch_parity_report.html").write_text(doc, encoding="utf-8")


def verify_arch_parity(
    config: MarionetteConfig,
    export_dir: Path,
    *,
    robot_ids: Sequence[str] | None = None,
    output_dir: Path | None = None,
    cmd_runner: Callable[..., Any] | None = None,
) -> ArchParityReport:
    """Build each robot's ``Dockerfile.hw`` for its target arch and run in-container smoke checks."""
    selected = list(robot_ids) if robot_ids is not None else sorted(config.robots)
    runner = cmd_runner if callable(cmd_runner) else subprocess.run
    out_dir = output_dir or export_dir
    results: dict[str, ArchParityResult] = {}

    # Collect all robot-private packages to detect cross-robot leaks inside each built image.
    all_robot_private: dict[str, set[str]] = {}
    for rid, rcfg in config.robots.items():
        all_robot_private[rid] = set(rcfg.packages)

    for rid in selected:
        if rid not in config.robots:
            raise KeyError(f"Unknown robot_id {rid!r}.")
        robot = config.robots[rid]
        platform = f"linux/{robot.arch}"
        expected_uname = _EXPECTED_UNAME.get(robot.arch.strip().lower(), robot.arch)
        tag = f"marionette-parity-{rid}:{robot.arch}"
        bundle_dir = export_dir / rid
        manifest_path = bundle_dir / "marionette-manifest.json"
        t0 = time.monotonic()

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        expected_pkgs = sorted(str(p) for p in manifest.get("packages", []))
        needs_dds = bool(manifest.get("dds", {}).get("filename"))
        forbidden_pkgs = set()
        for other_rid, pkgs in all_robot_private.items():
            if other_rid != rid:
                forbidden_pkgs.update(pkgs)

        build_proc = runner(
            [
                "docker",
                "buildx",
                "build",
                "--platform",
                platform,
                "--load",
                "-t",
                tag,
                "-f",
                str(bundle_dir / "Dockerfile.hw"),
                str(bundle_dir),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if getattr(build_proc, "returncode", 1) != 0:
            err = (
                str(getattr(build_proc, "stderr", "") or "").strip()
                or str(getattr(build_proc, "stdout", "") or "").strip()
                or "docker buildx build failed"
            )
            results[rid] = ArchParityResult(
                robot_id=rid,
                board=robot.board,
                target_arch=robot.arch,
                platform=platform,
                image_tag=tag,
                passed=False,
                uname_m=None,
                expected_packages=expected_pkgs,
                installed_packages=[],
                leaked_packages=[],
                models_verified=False,
                config_header_present=False,
                udev_present=False,
                dds_present=False,
                image_size_mb=None,
                duration_s=round(time.monotonic() - t0, 2),
                error=err[-500:],
            )
            continue

        inspect_proc = runner(
            ["docker", "image", "inspect", tag, "--format", "{{.Architecture}} {{.Size}}"],
            capture_output=True,
            text=True,
            check=False,
        )
        image_size_mb: float | None = None
        if getattr(inspect_proc, "returncode", 1) == 0:
            parts = str(getattr(inspect_proc, "stdout", "") or "").strip().split()
            if len(parts) == 2:
                try:
                    image_size_mb = round(int(parts[1]) / (1024 * 1024), 1)
                except ValueError:
                    image_size_mb = None

        run_proc = runner(
            [
                "docker",
                "run",
                "--rm",
                "--platform",
                platform,
                "--entrypoint",
                "/bin/bash",
                tag,
                "-lc",
                _smoke_script(rid, config.target.ros_distro),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if getattr(run_proc, "returncode", 1) != 0:
            err = (
                str(getattr(run_proc, "stderr", "") or "").strip()
                or str(getattr(run_proc, "stdout", "") or "").strip()
                or "in-container smoke check failed"
            )
            results[rid] = ArchParityResult(
                robot_id=rid,
                board=robot.board,
                target_arch=robot.arch,
                platform=platform,
                image_tag=tag,
                passed=False,
                uname_m=None,
                expected_packages=expected_pkgs,
                installed_packages=[],
                leaked_packages=[],
                models_verified=False,
                config_header_present=False,
                udev_present=False,
                dds_present=False,
                image_size_mb=image_size_mb,
                duration_s=round(time.monotonic() - t0, 2),
                error=err[-500:],
            )
            continue

        raw_out = str(getattr(run_proc, "stdout", "") or "").strip().splitlines()
        smoke = json.loads(raw_out[-1]) if raw_out else {}
        uname_m = str(smoke.get("uname_m", ""))
        installed = sorted(str(p) for p in smoke.get("installed_packages", []))
        installed_set = set(installed)
        missing_pkgs = [p for p in expected_pkgs if p not in installed_set]
        leaked_pkgs = sorted(forbidden_pkgs & installed_set)
        models_ok = bool(smoke.get("models_verified", False))
        hdr_ok = bool(smoke.get("config_header_present", False))
        udev_ok = bool(smoke.get("udev_present", False))
        dds_ok = bool(smoke.get("dds_present", False))

        issues: list[str] = []
        if uname_m != expected_uname:
            issues.append(f"uname -m={uname_m!r} (expected {expected_uname!r})")
        if missing_pkgs:
            issues.append(f"missing packages: {missing_pkgs}")
        if leaked_pkgs:
            issues.append(f"leaked packages: {leaked_pkgs}")
        if not models_ok:
            issues.append("model sha256 verification failed")
        if not hdr_ok:
            issues.append("missing marionette_config.h")
        if not udev_ok:
            issues.append(f"missing 99-marionette-{rid}.rules")
        if needs_dds and not dds_ok:
            issues.append("missing DDS XML")

        results[rid] = ArchParityResult(
            robot_id=rid,
            board=robot.board,
            target_arch=robot.arch,
            platform=platform,
            image_tag=tag,
            passed=not issues,
            uname_m=uname_m,
            expected_packages=expected_pkgs,
            installed_packages=[p for p in installed if p in set(expected_pkgs) | forbidden_pkgs],
            leaked_packages=leaked_pkgs,
            models_verified=models_ok,
            config_header_present=hdr_ok,
            udev_present=udev_ok,
            dds_present=dds_ok,
            image_size_mb=image_size_mb,
            duration_s=round(time.monotonic() - t0, 2),
            error="; ".join(issues) if issues else None,
        )

    report = ArchParityReport(
        project=config.project,
        config_sha256=compute_config_sha256(config),
        robots=results,
        passed=bool(results) and all(r.passed for r in results.values()),
    )
    _write_parity_outputs(out_dir, report)
    return report


__all__ = [
    "ArchParityReport",
    "ArchParityResult",
    "verify_arch_parity",
]
