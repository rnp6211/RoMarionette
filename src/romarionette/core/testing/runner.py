"""Deterministic wave scheduling, ROS domain isolation, filtering, and sim-time stage timing."""

from __future__ import annotations

import hashlib
import os
import shlex
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from romarionette.core.workspace.schema import TestSuiteConfig

WAVE_ORDER: tuple[str, ...] = ("readonly-parallel", "mutating-fast", "mutating-slow")


@dataclass(frozen=True, slots=True)
class TestCaseSpec:
    """Metadata describing a selectable, wave-scheduled verification test case."""

    __test__ = False

    id: str
    tier: int | str
    priority: int = 100
    wave: str = "mutating-fast"
    packages: tuple[str, ...] = ()
    stage: str | None = None


def allocate_domain_id(seed: str | None = None, *, base: int = 100, span: int = 100) -> int:
    """Deterministically map ``seed`` (or current PID) into ``[base, base + span - 1]``."""
    if base < 0:
        raise ValueError(f"Invalid base {base!r}: base must be >= 0.")
    if span <= 0:
        raise ValueError(f"Invalid span {span!r}: span must be > 0.")

    key = str(os.getpid()) if seed is None else seed
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    offset = int.from_bytes(digest[:8], "big") % span
    return base + offset


def filter_by_tier(cases: list[TestCaseSpec], tier: int | str | None) -> list[TestCaseSpec]:
    """Filter test cases strictly by tier; priority never participates in filtering."""
    if tier is None:
        return list(cases)
    if isinstance(tier, bool):
        raise ValueError(f"Invalid tier {tier!r}: bool is not a valid tier.")  # noqa: TRY004
    return [case for case in cases if type(case.tier) is type(tier) and case.tier == tier]


def filter_by_changed_packages(
    cases: list[TestCaseSpec],
    changed_packages: set[str],
) -> list[TestCaseSpec]:
    """Select cases intersecting ``changed_packages`` (or empty-package cases if set is empty)."""
    if not changed_packages:
        return [case for case in cases if not case.packages]
    return [case for case in cases if any(pkg in changed_packages for pkg in case.packages)]


def schedule_waves(cases: list[TestCaseSpec]) -> dict[str, list[TestCaseSpec]]:
    """Group test cases into ``WAVE_ORDER`` buckets sorted by ``(priority, id)``."""
    buckets: dict[str, list[TestCaseSpec]] = {wave: [] for wave in WAVE_ORDER}
    for case in cases:
        if case.wave not in buckets:
            raise ValueError(f"Unknown wave {case.wave!r}: expected one of {WAVE_ORDER}.")
        buckets[case.wave].append(case)

    for wave_cases in buckets.values():
        wave_cases.sort(key=lambda case: (case.priority, case.id))
    return buckets


class ScenarioSequence:
    """Lightweight fluent sim-time stage timer driven by an injected ``clock_fn``."""

    def __init__(self) -> None:
        self._stages: list[tuple[str, list[tuple[str, Callable[[], Any]]]]] = []

    def stage(self, name: str) -> ScenarioSequence:
        """Start a new named timing stage and return ``self`` for chaining."""
        if not name or not name.strip():
            raise ValueError("Stage name must be a non-empty string.")
        self._stages.append((name, []))
        return self

    def step(self, label: str, fn: Callable[[], Any]) -> ScenarioSequence:
        """Append a callable step to the current stage and return ``self`` for chaining."""
        if not self._stages:
            raise ValueError("Cannot add a step before starting a stage via stage(name).")
        if not label or not label.strip():
            raise ValueError("Step label must be a non-empty string.")
        self._stages[-1][1].append((label, fn))
        return self

    def run(
        self,
        clock_fn: Callable[[], float],
        *,
        on_stage: Callable[[str, str, float], None] | None = None,
        on_step: Callable[[str, str, str, float], None] | None = None,
    ) -> list[dict[str, float | str]]:
        """Execute stages sequentially and record per-stage ``sim_time_s`` via ``clock_fn``."""
        results: list[dict[str, float | str]] = []
        for stage_name, steps in self._stages:
            start_s = float(clock_fn())
            if on_stage is not None:
                on_stage("start", stage_name, 0.0)
            for label, fn in steps:
                step_start = float(clock_fn())
                if on_step is not None:
                    on_step("start", stage_name, label, 0.0)
                fn()
                step_end = float(clock_fn())
                if on_step is not None:
                    on_step("end", stage_name, label, step_end - step_start)
            end_s = float(clock_fn())
            elapsed_s = end_s - start_s
            if on_stage is not None:
                on_stage("end", stage_name, elapsed_s)
            results.append({"stage": stage_name, "sim_time_s": elapsed_s})
        return results


@dataclass(frozen=True, slots=True)
class SuiteExecutionResult:
    """Captured result of executing a configured test suite."""

    name: str
    returncode: int
    stdout: str
    stderr: str
    command: list[str]


SubprocessRunner = Callable[..., subprocess.CompletedProcess[Any]]


def _default_subprocess_runner(
    cmd: list[str],
    *,
    cwd: Path,
    env: Mapping[str, str] | None = None,
    stream_output: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Execute ``cmd`` in ``cwd`` without raising on non-zero exit codes."""
    if not stream_output:
        return subprocess.run(
            cmd,
            cwd=cwd,
            env=dict(env) if env is not None else None,
            check=False,
            capture_output=True,
            text=True,
        )

    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=dict(env) if env is not None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    captured_lines: list[str] = []
    if proc.stdout is not None:
        for line in proc.stdout:
            sys.stdout.write(line)
            sys.stdout.flush()
            captured_lines.append(line)
    returncode = proc.wait()
    return subprocess.CompletedProcess(cmd, returncode, stdout="".join(captured_lines), stderr="")


def _coerce_output(value: str | bytes | None) -> str:
    """Normalize captured subprocess stdout/stderr into a string."""
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def detect_changed_packages(
    workspace_root: Path,
    *,
    base_ref: str = "HEAD",
    runner: SubprocessRunner | None = None,
) -> set[str]:
    """Return ROS package names under ``src/`` touched in ``git diff --name-only <base_ref>``."""
    if not base_ref or not base_ref.strip():
        raise ValueError("base_ref must be a non-empty string.")

    exec_runner = _default_subprocess_runner if runner is None else runner
    proc = exec_runner(["git", "diff", "--name-only", base_ref], cwd=workspace_root)
    if proc.returncode != 0:
        stderr = _coerce_output(proc.stderr).strip()
        raise RuntimeError(f"git diff failed with exit code {proc.returncode}: {stderr}")

    src_dir = workspace_root / "src"
    if not src_dir.is_dir():
        return set()

    package_dirs: list[tuple[PurePosixPath, str]] = [
        (PurePosixPath(pkg_xml.parent.relative_to(workspace_root).as_posix()), pkg_xml.parent.name)
        for pkg_xml in src_dir.rglob("package.xml")
        if pkg_xml.is_file()
    ]
    if not package_dirs:
        return set()
    package_dirs.sort(key=lambda item: len(item[0].parts), reverse=True)

    changed: set[str] = set()
    for raw_line in _coerce_output(proc.stdout).splitlines():
        cleaned = raw_line.strip().replace("\\", "/")
        if not cleaned:
            continue
        changed_path = PurePosixPath(cleaned)
        for pkg_rel, pkg_name in package_dirs:
            if changed_path == pkg_rel or changed_path.is_relative_to(pkg_rel):
                changed.add(pkg_name)
                break
    return changed


def _build_suite_command(name: str, suite: TestSuiteConfig, workspace_root: Path) -> list[str]:
    """Resolve a ``TestSuiteConfig`` into an argv command list."""
    if suite.runner == "colcon":
        cmd = shlex.split(suite.cmd) if suite.cmd and suite.cmd.strip() else ["colcon", "test"]
        if suite.packages and "--packages-select" not in cmd:
            cmd.extend(["--packages-select", *suite.packages])
        return cmd

    if suite.runner == "pytest":
        cmd = (
            shlex.split(suite.cmd)
            if suite.cmd and suite.cmd.strip()
            else [sys.executable, "-m", "pytest"]
        )
        for pkg in suite.packages:
            cmd.append(f"src/{pkg}" if (workspace_root / "src" / pkg).is_dir() else pkg)
        return cmd

    if suite.runner == "command":
        if suite.cmd is None or not suite.cmd.strip():
            raise ValueError(f"Test suite {name!r} with runner='command' requires a non-empty cmd.")
        cmd = shlex.split(suite.cmd)
        if not cmd:
            raise ValueError(f"Test suite {name!r} with runner='command' requires a non-empty cmd.")
        return cmd

    raise ValueError(f"Unsupported test suite runner {suite.runner!r}.")


def execute_test_suite(
    name: str,
    suite: TestSuiteConfig,
    workspace_root: Path,
    *,
    domain_id: int,
    runner: SubprocessRunner | None = None,
    manifest_path: Path | None = None,
    backend: str | None = None,
    progress: str = "auto",
    tier: int | str | None = None,
    stage: str | None = None,
    artifact_dir: Path | None = None,
    profile: str | None = None,
    stream_output: bool | None = None,
    render_media: bool = False,
    require_expectations: str | None = None,
    chaos_profile: str | None = None,
    chaos_seed: int | None = None,
) -> SuiteExecutionResult:
    """Execute a configured test suite in ``workspace_root`` with ``ROS_DOMAIN_ID`` set."""
    if not name or not name.strip():
        raise ValueError("Test suite name must be a non-empty string.")
    if isinstance(domain_id, bool) or not isinstance(domain_id, int) or domain_id < 0:
        raise ValueError(f"Invalid domain_id {domain_id!r}: must be a non-negative integer.")

    command = _build_suite_command(name, suite, workspace_root)
    env = dict(os.environ)
    env["ROS_DOMAIN_ID"] = str(domain_id)

    if suite.runner == "pytest":
        if env.get("ROS_DISTRO") or backend == "ros2":
            env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
            if "romarionette.pytest_plugin.plugin" not in command:
                command.extend(["-p", "romarionette.pytest_plugin.plugin"])
            if "addopts=" not in command:
                command.extend(["-o", "addopts="])
        if manifest_path is not None:
            command.append(f"--marionette-manifest={manifest_path.resolve()}")
        if backend is not None:
            command.append(f"--marionette-backend={backend}")
        if progress and progress != "auto":
            command.append(f"--marionette-progress={progress}")
        if tier is not None:
            command.append(f"--marionette-tier={tier}")
        if stage is not None:
            command.append(f"--marionette-stage={stage}")
        if artifact_dir is not None:
            command.append(f"--marionette-artifact-dir={artifact_dir.resolve()}")
        if profile is not None:
            command.append(f"--marionette-profile={profile}")
        if render_media:
            command.append("--marionette-render-media")
        if require_expectations is not None:
            command.append(f"--marionette-require-expectations={require_expectations}")
        if chaos_profile is not None:
            command.append(f"--marionette-chaos={chaos_profile}")
        if chaos_seed is not None:
            command.append(f"--marionette-chaos-seed={chaos_seed}")

    should_stream = (progress == "on") if stream_output is None else stream_output
    if runner is None:
        proc = _default_subprocess_runner(
            command, cwd=workspace_root, env=env, stream_output=should_stream
        )
    else:
        proc = runner(command, cwd=workspace_root, env=env)
    return SuiteExecutionResult(
        name=name,
        returncode=int(proc.returncode),
        stdout=_coerce_output(proc.stdout),
        stderr=_coerce_output(proc.stderr),
        command=list(command),
    )


__all__ = [
    "WAVE_ORDER",
    "ScenarioSequence",
    "SuiteExecutionResult",
    "TestCaseSpec",
    "allocate_domain_id",
    "detect_changed_packages",
    "execute_test_suite",
    "filter_by_changed_packages",
    "filter_by_tier",
    "schedule_waves",
]
