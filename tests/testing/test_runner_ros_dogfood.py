"""Anti-false-positive unit tests for ROS 2 dogfooding in runner and orchestrator."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from romarionette.core.testing.orchestrator import TestRunConfig, run_test_session
from romarionette.core.testing.runner import execute_test_suite
from romarionette.core.workspace.schema import MarionetteConfig, TestSuiteConfig


def _make_config() -> MarionetteConfig:
    return MarionetteConfig.model_validate(
        {
            "version": 1,
            "project": "dogfood_demo",
            "target": {
                "profile": "humble-fortress",
                "ubuntu": "22.04",
                "ros_distro": "humble",
                "gazebo": "fortress",
            },
            "test_suites": {
                "tier2_control": {
                    "runner": "pytest",
                    "packages": ["tests/test_tier2_control.py"],
                    "priority": "P1",
                }
            },
        }
    )


def test_execute_test_suite_ros2_injects_plugin_autoload_and_flags(tmp_path: Path) -> None:
    captured: dict[str, Any] = {}

    def fake_runner(cmd: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> Any:
        captured["cmd"] = list(cmd)
        captured["env"] = dict(env or {})
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    suite = TestSuiteConfig(runner="pytest", packages=["tests/test_tier2_control.py"])
    artifact_dir = tmp_path / "art"
    manifest_path = tmp_path / "marionette.yaml"

    result = execute_test_suite(
        "tier2_control",
        suite,
        tmp_path,
        domain_id=50,
        runner=fake_runner,
        manifest_path=manifest_path,
        backend="ros2",
        progress="on",
        artifact_dir=artifact_dir,
    )

    assert result.returncode == 0
    assert captured["env"]["ROS_DOMAIN_ID"] == "50"
    assert captured["env"]["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] == "1"
    cmd = captured["cmd"]
    assert "-p" in cmd and "romarionette.pytest_plugin.plugin" in cmd
    assert "-o" in cmd and "addopts=" in cmd
    assert f"--marionette-manifest={manifest_path}" in cmd
    assert "--marionette-backend=ros2" in cmd
    assert "--marionette-progress=on" in cmd
    assert f"--marionette-artifact-dir={artifact_dir}" in cmd


def test_run_test_session_attach_preserves_env_ros_domain_id(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setenv("ROS_DOMAIN_ID", "50")
    captured_domain: list[str] = []

    def fake_runner(cmd: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> Any:
        captured_domain.append((env or {}).get("ROS_DOMAIN_ID", ""))
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    outcome = run_test_session(
        tmp_path,
        _make_config(),
        TestRunConfig(attach=True, backend="ros2", progress="on"),
        runner=fake_runner,
    )

    assert outcome.domain_id == 50
    assert captured_domain == ["50"]
    assert outcome.artifact_dir is not None


def test_run_test_session_no_attach_allocates_isolated_domain_id(
    tmp_path: Path, monkeypatch: Any
) -> None:
    monkeypatch.setenv("ROS_DOMAIN_ID", "50")

    def fake_runner(cmd: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> Any:
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    outcome = run_test_session(
        tmp_path,
        _make_config(),
        TestRunConfig(attach=False),
        runner=fake_runner,
    )

    assert 100 <= outcome.domain_id <= 199


def test_run_test_session_failing_suite_produces_root_cause_card(tmp_path: Path) -> None:
    def fake_runner(cmd: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> Any:
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="AssertionError: drift > 0.01")

    outcome = run_test_session(
        tmp_path,
        _make_config(),
        TestRunConfig(backend="ros2"),
        runner=fake_runner,
    )

    assert outcome.exit_code == 1
    assert outcome.root_cause_card is not None
    assert "drift > 0.01" in outcome.root_cause_card


def test_run_test_session_resolves_relative_output_and_manifest(
    tmp_path: Path, monkeypatch: Any
) -> None:
    ws = tmp_path / "examples" / "demo_ws"
    ws.mkdir(parents=True)
    manifest = ws / "marionette.yaml"
    manifest.write_text("version: 1\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    captured: list[list[str]] = []

    def fake_runner(cmd: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> Any:
        captured.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    rel_ws = Path("examples/demo_ws")
    rel_out = Path("examples/demo_ws/.marionette/artifacts/run1")
    outcome = run_test_session(
        rel_ws,
        _make_config(),
        TestRunConfig(backend="ros2", output_dir=rel_out),
        runner=fake_runner,
    )

    assert outcome.exit_code == 0
    assert captured
    cmd = captured[0]
    expected_art = (tmp_path / rel_out / "tier2_control").resolve()
    expected_manifest = manifest.resolve()
    assert f"--marionette-artifact-dir={expected_art}" in cmd
    assert f"--marionette-manifest={expected_manifest}" in cmd
    assert not (ws / "examples").exists()


def test_execute_test_suite_resolves_relative_artifact_and_manifest(
    tmp_path: Path, monkeypatch: Any
) -> None:
    ws = tmp_path / "examples" / "demo_ws"
    ws.mkdir(parents=True)
    manifest = ws / "marionette.yaml"
    manifest.write_text("version: 1\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    captured: list[str] = []

    def fake_runner(cmd: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> Any:
        captured.extend(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    suite = TestSuiteConfig(runner="pytest", packages=["tests/test_tier2_control.py"])
    execute_test_suite(
        "tier2_control",
        suite,
        Path("examples/demo_ws"),
        domain_id=50,
        runner=fake_runner,
        manifest_path=Path("examples/demo_ws/marionette.yaml"),
        artifact_dir=Path("examples/demo_ws/.marionette/artifacts/run1/tier2_control"),
    )

    expected_art = (
        tmp_path / "examples/demo_ws/.marionette/artifacts/run1/tier2_control"
    ).resolve()
    assert f"--marionette-artifact-dir={expected_art}" in captured
    assert f"--marionette-manifest={manifest.resolve()}" in captured
