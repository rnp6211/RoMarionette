"""CLI and pytest plugin smoke tests for RoMarionette."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

import romarionette.cli.main as cli_main
from romarionette import __version__
from romarionette.cli.main import app
from romarionette.core.workspace.workspace import init_workspace

runner = CliRunner()

EXPECTED_COMMANDS = [
    "ui",
    "init",
    "ready",
    "doctor",
    "sync",
    "refs",
    "skills",
    "audit",
    "test",
    "compare",
    "render",
    "coverage",
    "replay",
    "harvest",
    "agent",
    "mock-agent",
    "client",
    "export",
    "deploy",
    "pipeline",
    "guard-hook",
]


def test_pyproject_has_only_romarionette_script() -> None:
    try:
        import tomllib
    except ModuleNotFoundError:  # pragma: no cover - Python 3.10
        import tomli as tomllib  # type: ignore[no-redef]

    data = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    scripts = data["project"]["scripts"]
    assert list(scripts.keys()) == ["romarionette"]


def test_pyproject_has_all_optional_extra() -> None:
    try:
        import tomllib
    except ModuleNotFoundError:  # pragma: no cover - Python 3.10
        import tomli as tomllib  # type: ignore[no-redef]

    data = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    extras = data["project"]["optional-dependencies"]
    assert "all" in extras
    all_deps = set(extras["all"])
    for extra_name in ("tui", "profiler", "mcap", "media", "agent"):
        assert set(extras[extra_name]).issubset(all_deps)


def test_cli_help_lists_all_subcommands() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for command in EXPECTED_COMMANDS:
        assert command in result.output


def test_cli_version_flag() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip() == f"romarionette {__version__}"


def test_no_not_implemented_stubs_remain() -> None:
    assert not hasattr(cli_main, "_not_implemented")


def test_cli_ui_launches_and_handles_missing_optional_dep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    launched: list[Path] = []
    monkeypatch.setattr(cli_main, "launch_tui", lambda root: launched.append(root))

    ok_result = runner.invoke(app, ["ui", "--path", str(tmp_path)])
    assert ok_result.exit_code == 0
    assert launched == [tmp_path]

    def _raise_missing(root: Path) -> None:
        raise RuntimeError("Install optional dependency: pip install 'romarionette[tui]'")

    monkeypatch.setattr(cli_main, "launch_tui", _raise_missing)
    err_result = runner.invoke(app, ["ui", "--path", str(tmp_path)])
    assert err_result.exit_code == 1
    assert "Error: Install optional dependency" in err_result.output


def test_cli_replay_prints_events_with_limit_and_handles_missing(tmp_path: Path) -> None:
    recording = tmp_path / "events.jsonl"
    recording.write_text(
        "\n".join(
            [
                json.dumps({"sim_time": 0.1, "topic": "/clock", "payload": {"seq": 1}}),
                json.dumps({"sim_time": 0.2, "topic": "/odom", "payload": {"x": 1.5}}),
                json.dumps({"sim_time": 0.3, "topic": "/odom", "payload": {"x": 2.0}}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    result = runner.invoke(app, ["replay", str(recording), "--limit", "2"])
    assert result.exit_code == 0
    lines = result.output.strip().splitlines()
    assert len(lines) == 2
    assert lines[0] == '[0.1] /clock {"seq": 1}'
    assert lines[1] == '[0.2] /odom {"x": 1.5}'

    missing_result = runner.invoke(app, ["replay", str(tmp_path / "missing.jsonl")])
    assert missing_result.exit_code == 1
    assert "Error:" in missing_result.output


def test_cli_harvest_copies_unique_snapshots(tmp_path: Path) -> None:
    artifact_dir = tmp_path / "artifacts"
    dest_dir = tmp_path / "harvest"

    empty_result = runner.invoke(app, ["harvest", str(artifact_dir), "--dest", str(dest_dir)])
    assert empty_result.exit_code == 0
    assert empty_result.output.strip() == "No new anomaly snapshots."

    snapshots_dir = artifact_dir / "snapshots"
    snapshots_dir.mkdir(parents=True)
    (snapshots_dir / "anomaly.png").write_bytes(b"png-data")

    copied_result = runner.invoke(app, ["harvest", str(artifact_dir), "--dest", str(dest_dir)])
    assert copied_result.exit_code == 0
    assert "anomaly.png" in copied_result.output
    assert (dest_dir / "anomaly.png").is_file()

    dedup_result = runner.invoke(app, ["harvest", str(artifact_dir), "--dest", str(dest_dir)])
    assert dedup_result.exit_code == 0
    assert dedup_result.output.strip() == "No new anomaly snapshots."


def test_cli_agent_dry_run_and_runtime_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    missing_result = runner.invoke(app, ["agent", "--path", str(tmp_path), "--dry-run"])
    assert missing_result.exit_code == 1
    assert "Error:" in missing_result.output

    assert runner.invoke(app, ["init", "--path", str(tmp_path)]).exit_code == 0

    dry_result = runner.invoke(
        app, ["agent", "--profile", "sim", "--port", "9001", "--path", str(tmp_path), "--dry-run"]
    )
    assert dry_result.exit_code == 0
    assert "http://localhost:9001" in dry_result.output

    def _raise_missing(workspace_root: Path, *, profile: str = "sim") -> object:
        raise RuntimeError("Install optional dependency: pip install 'romarionette[agent]'")

    import romarionette.cli.agent as cli_agent

    monkeypatch.setattr(cli_agent, "create_agent_app", _raise_missing)
    err_result = runner.invoke(app, ["agent", "--path", str(tmp_path)])
    assert err_result.exit_code == 1
    assert "Error: Install optional dependency" in err_result.output


def test_cli_mock_agent_emits_telemetry_json_lines() -> None:
    result = runner.invoke(app, ["mock-agent", "--deadman-ms", "250", "--ticks", "2"])
    assert result.exit_code == 0
    lines = result.output.strip().splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    second = json.loads(lines[1])
    assert first["sim_time"] == 0.0
    assert second["sim_time"] == 0.1
    assert "pose" in first
    assert "state" in first


def test_cli_client_dev_dry_run(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        [
            "client",
            "dev",
            "--target",
            "http://localhost:8081",
            "--path",
            str(tmp_path),
            "--dry-run",
        ],
    )
    assert result.exit_code == 0
    assert (
        result.output.strip()
        == f"Client proxy target: http://localhost:8081 (workspace: {tmp_path})"
    )


def test_cli_export_and_deploy_dry_run(tmp_path: Path) -> None:
    _write_manifest_with_robots(tmp_path)
    out_dir = tmp_path / "exports"

    assert runner.invoke(app, ["sync", "--path", str(tmp_path)]).exit_code == 0

    export_result = runner.invoke(
        app,
        [
            "export",
            "--robot",
            "rover_1",
            "--format",
            "bundle",
            "--output",
            str(out_dir),
            "--path",
            str(tmp_path),
        ],
    )
    assert export_result.exit_code == 0
    assert "marionette-manifest.json" in export_result.output
    assert "rover_1.tar.gz" in export_result.output
    assert (out_dir / "rover_1" / "rover_1.tar.gz").is_file()

    export_all_result = runner.invoke(
        app,
        [
            "export",
            "--all",
            "--format",
            "bundle",
            "--output",
            str(out_dir / "all"),
            "--path",
            str(tmp_path),
        ],
    )
    assert export_all_result.exit_code == 0
    assert "export-manifest.json" in export_all_result.output

    bad_export = runner.invoke(
        app,
        ["export", "--robot", "unknown", "--output", str(out_dir), "--path", str(tmp_path)],
    )
    assert bad_export.exit_code == 1
    assert "Error:" in bad_export.output

    deploy_result = runner.invoke(
        app,
        [
            "deploy",
            "--robot",
            "rover_1",
            "--host",
            "rover@192.168.1.50",
            "--path",
            str(tmp_path),
            "--dry-run",
        ],
    )
    assert deploy_result.exit_code == 0
    assert "ssh rover@192.168.1.50" in deploy_result.output
    assert "romarionette doctor --profile hw --robot rover_1" in deploy_result.output

    pipeline_result = runner.invoke(
        app,
        [
            "pipeline",
            "--path",
            str(tmp_path),
            "--stages",
            "export",
            "--format",
            "bundle",
            "--output",
            str(out_dir / "pipeline"),
        ],
    )
    assert pipeline_result.exit_code == 0
    assert "[PASSED] export" in pipeline_result.output
    assert (out_dir / "pipeline" / "pipeline_report.json").is_file()

    bad_deploy = runner.invoke(
        app,
        ["deploy", "--robot", "unknown", "--host", "rover@192.168.1.50", "--path", str(tmp_path)],
    )
    assert bad_deploy.exit_code == 1
    assert "Error:" in bad_deploy.output


def test_cli_test_dry_run_prints_domain_and_waves(tmp_path: Path) -> None:
    init_result = runner.invoke(app, ["init", "--path", str(tmp_path)])
    assert init_result.exit_code == 0

    dry_result = runner.invoke(app, ["test", "--path", str(tmp_path), "--dry-run"])
    assert dry_result.exit_code == 0
    assert "ROS_DOMAIN_ID=" in dry_result.output
    assert "readonly-parallel" in dry_result.output
    assert "mutating-fast" in dry_result.output
    assert "mutating-slow" in dry_result.output


def test_cli_test_errors_exit_one(tmp_path: Path) -> None:
    missing_result = runner.invoke(app, ["test", "--path", str(tmp_path), "--dry-run"])
    assert missing_result.exit_code == 1
    assert "Error:" in missing_result.output

    _write_manifest_with_contracts(tmp_path)
    bad_tier_result = runner.invoke(
        app, ["test", "--path", str(tmp_path), "--tier", "invalid", "--dry-run"]
    )
    assert bad_tier_result.exit_code == 1
    assert "Error:" in bad_tier_result.output

    run_result = runner.invoke(
        app, ["test", "--path", str(tmp_path), "--tier", "1", "--stage", "nav"]
    )
    assert run_result.exit_code == 0
    assert "ROS_DOMAIN_ID=" in run_result.output


def test_cli_init_doctor_ready_sync_and_refs_sync(tmp_path: Path) -> None:
    init_result = runner.invoke(
        app,
        ["init", "--role", "robot", "--target", "humble-fortress", "--path", str(tmp_path)],
    )
    assert init_result.exit_code == 0
    assert "Initialized" in init_result.output
    assert (tmp_path / "marionette.yaml").is_file()

    doctor_result = runner.invoke(app, ["doctor", "--profile", "sim", "--path", str(tmp_path)])
    assert doctor_result.exit_code == 1
    assert "[OK] manifest_exists:" in doctor_result.output
    assert "[OK] manifest_valid:" in doctor_result.output
    assert "[FAIL] skills_agent_freshness:" in doctor_result.output

    skills_sync_result = runner.invoke(app, ["skills", "sync", "--path", str(tmp_path)])
    assert skills_sync_result.exit_code == 0
    doctor_clean = runner.invoke(app, ["doctor", "--profile", "sim", "--path", str(tmp_path)])
    assert doctor_clean.exit_code == 0

    ready_result = runner.invoke(app, ["ready", "--path", str(tmp_path)])
    assert ready_result.exit_code == 0
    assert "[OK] manifest_valid:" in ready_result.output
    assert (tmp_path / ".marionette" / "refs" / "INDEX.md").is_file()
    assert (tmp_path / ".marionette" / "generated" / "marionette_runtime.yaml").is_file()

    sync_result = runner.invoke(app, ["sync", "--path", str(tmp_path)])
    assert sync_result.exit_code == 0
    assert "marionette_runtime.yaml" in sync_result.output

    refs_result = runner.invoke(app, ["refs", "sync", "--dry-run", "--path", str(tmp_path)])
    assert refs_result.exit_code == 0
    assert str(tmp_path / ".marionette" / "refs") in refs_result.output


def test_cli_error_exits_one(tmp_path: Path) -> None:
    bad_init = runner.invoke(app, ["init", "--role", "invalid", "--path", str(tmp_path)])
    assert bad_init.exit_code == 1

    missing_ready = runner.invoke(app, ["ready", "--path", str(tmp_path)])
    assert missing_ready.exit_code == 1

    missing_sync = runner.invoke(app, ["sync", "--path", str(tmp_path)])
    assert missing_sync.exit_code == 1

    failing_doctor = runner.invoke(app, ["doctor", "--path", str(tmp_path)])
    assert failing_doctor.exit_code == 1
    assert "[FAIL] manifest_exists:" in failing_doctor.output


def test_cli_default_path_uses_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    init_result = runner.invoke(app, ["init"])
    assert init_result.exit_code == 0
    assert (tmp_path / "marionette.yaml").is_file()

    doctor_result = runner.invoke(app, ["doctor"])
    assert doctor_result.exit_code == 1
    assert "[FAIL] skills_agent_freshness:" in doctor_result.output

    sync_result = runner.invoke(app, ["skills", "sync"])
    assert sync_result.exit_code == 0
    doctor_clean = runner.invoke(app, ["doctor"])
    assert doctor_clean.exit_code == 0
    assert "[OK] manifest_valid:" in doctor_clean.output


def test_pytest_plugin_registers_marker_without_manifest(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "--markers"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert "marionette_covers" in proc.stdout


def test_pytest_plugin_fixtures_work_without_gazebo(
    marionette_sim: object,
    marionette_bag: object,
    marionette_assert: object,
) -> None:
    from romarionette.core import Pose
    from romarionette.core.sim import MarionetteBagHelper, MarionetteSimHelper

    assert isinstance(marionette_sim, MarionetteSimHelper)
    assert isinstance(marionette_bag, MarionetteBagHelper)
    assert marionette_sim.teleport("rover", Pose(x=1.0, y=2.0)) is True
    assert marionette_sim.wait_sim(0.25) == pytest.approx(0.25)
    assert marionette_bag.events() == []
    assert marionette_bag.markers() == []
    assert marionette_bag.sim_duration_s() == 0.0
    assert marionette_assert.pose_within(Pose(x=1.0, y=2.0), Pose(x=1.01, y=2.01)) is True  # type: ignore[attr-defined]
    assert marionette_assert.pose_within(Pose(x=1.0, y=2.0), Pose(x=1.1, y=2.0)) is False  # type: ignore[attr-defined]


def test_core_reexports_phase3_symbols() -> None:
    from romarionette import core

    expected = [
        "WAVE_ORDER",
        "Pose",
        "ScenarioSequence",
        "SimBridgeClient",
        "TestCaseSpec",
        "allocate_domain_id",
        "build_bridge_command",
        "filter_by_changed_packages",
        "filter_by_tier",
        "schedule_waves",
    ]
    for name in expected:
        assert hasattr(core, name)


def _write_manifest_with_contracts(workspace: Path) -> None:
    manifest = workspace / "marionette.yaml"
    manifest.write_text(
        """version: 1
project: test-rover
target:
  profile: humble-fortress
  ubuntu: "22.04"
  ros_distro: humble
  gazebo: fortress
subsystems:
  localization:
    contracts:
      - id: loc.odom
        required_tier: 1
""",
        encoding="utf-8",
    )


def _write_manifest_with_robots(workspace: Path) -> None:
    manifest = workspace / "marionette.yaml"
    manifest.write_text(
        """version: 1
project: test-rover
target:
  profile: humble-fortress
  ubuntu: "22.04"
  ros_distro: humble
  gazebo: fortress
robots:
  rover_1:
    board: jetson-orin-nano
    packages:
      - rover_nav
""",
        encoding="utf-8",
    )


def test_cli_audit_clean_and_violation(tmp_path: Path) -> None:
    init_result = runner.invoke(app, ["init", "--path", str(tmp_path)])
    assert init_result.exit_code == 0

    src_dir = tmp_path / "src" / "pkg"
    src_dir.mkdir(parents=True)
    node_file = src_dir / "node.py"
    node_file.write_text("def step(dt: float) -> float:\n    return dt\n", encoding="utf-8")

    clean_result = runner.invoke(app, ["audit", "--path", str(tmp_path)])
    assert clean_result.exit_code == 0
    assert clean_result.output.strip() == "Audit passed: 0 violations."

    node_file.write_text("import time\n\ntime.sleep(1.0)\n", encoding="utf-8")
    violation_result = runner.invoke(app, ["audit", "--path", str(tmp_path)])
    assert violation_result.exit_code == 1
    assert f"{node_file}:3:" in violation_result.output


def test_cli_audit_missing_manifest_exits_one(tmp_path: Path) -> None:
    result = runner.invoke(app, ["audit", "--path", str(tmp_path)])
    assert result.exit_code == 1
    assert "Error:" in result.output


def test_cli_coverage_pass_missing_and_over_tiered(tmp_path: Path) -> None:
    _write_manifest_with_contracts(tmp_path)
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    test_file = tests_dir / "test_loc.py"

    missing_result = runner.invoke(app, ["coverage", "--path", str(tmp_path)])
    assert missing_result.exit_code == 1
    assert "[GAP] localization.loc.odom: missing" in missing_result.output

    test_file.write_text(
        """@marionette.covers("localization", "loc.odom", 2)
def test_odom_slow():
    pass
""",
        encoding="utf-8",
    )
    over_tiered_result = runner.invoke(app, ["coverage", "--path", str(tmp_path)])
    assert over_tiered_result.exit_code == 1
    assert "[GAP] localization.loc.odom: over_tiered" in over_tiered_result.output
    assert "required=1, found=[2]" in over_tiered_result.output

    custom_tests = tmp_path / "custom_tests"
    custom_tests.mkdir()
    (custom_tests / "test_odom.py").write_text(
        """@marionette.covers("localization", "loc.odom", 1)
def test_odom_fast():
    pass
""",
        encoding="utf-8",
    )
    pass_result = runner.invoke(
        app,
        ["coverage", "--path", str(tmp_path), "--tests-dir", str(custom_tests)],
    )
    assert pass_result.exit_code == 0
    assert pass_result.output.strip() == "Coverage passed: 1 test marker(s) checked."


def test_cli_coverage_missing_manifest_exits_one(tmp_path: Path) -> None:
    result = runner.invoke(app, ["coverage", "--path", str(tmp_path)])
    assert result.exit_code == 1
    assert "Error:" in result.output


def test_cli_init_client_lang_and_ready_default_no_ready(tmp_path: Path) -> None:
    client_dir = tmp_path / "client_ts"
    res = runner.invoke(
        app,
        ["init", "--role", "client", "--lang", "typescript", "--path", str(client_dir)],
    )
    assert res.exit_code == 0
    manifest_text = (client_dir / "marionette-client.yaml").read_text(encoding="utf-8")
    assert "language: typescript" in manifest_text
    # Default is --no-ready, so refs/ should not be hydrated
    assert not (client_dir / ".marionette" / "refs").exists()

    bad = runner.invoke(
        app,
        ["init", "--role", "client", "--lang", "rust", "--path", str(tmp_path / "bad_client")],
    )
    assert bad.exit_code == 1
    assert "Error:" in bad.output


def test_cli_init_with_ready_flag_hydrates_workspace(tmp_path: Path) -> None:
    ws = tmp_path / "ready_robot"
    res = runner.invoke(app, ["init", "--role", "robot", "--ready", "--path", str(ws)])
    assert res.exit_code == 0
    assert (ws / ".marionette" / "refs" / "INDEX.md").is_file()
    assert (ws / ".agents" / "skills" / "marionette-refs-lookup" / "SKILL.md").is_file()
    assert (ws / ".claude" / "skills" / "marionette-refs-lookup" / "SKILL.md").is_file()
    assert not (ws / ".marionette" / "skills").exists()
    assert (ws / ".marionette" / "generated" / "marionette_runtime.yaml").is_file()


def test_cli_skills_list_sync_and_check(tmp_path: Path) -> None:
    ws = tmp_path / "skills_ws"
    init_workspace(ws, role="robot", target_profile="humble-fortress")
    user_skill = ws / ".agents" / "skills" / "my-skill" / "SKILL.md"
    user_skill.parent.mkdir(parents=True)
    user_skill.write_text(
        "---\nname: my-skill\ndescription: Use when working on my skill\n---\n\n# My Skill\n",
        encoding="utf-8",
    )

    check_before = runner.invoke(app, ["skills", "check", "--path", str(ws)])
    assert check_before.exit_code == 1
    assert "Missing:" in check_before.output

    sync_result = runner.invoke(app, ["skills", "sync", "--path", str(ws)])
    assert sync_result.exit_code == 0, sync_result.output
    assert "Wrote:" in sync_result.output
    assert "Mirrored:" in sync_result.output
    assert (ws / ".claude" / "skills" / "my-skill" / "SKILL.md").is_file()

    check_after = runner.invoke(app, ["skills", "check", "--path", str(ws)])
    assert check_after.exit_code == 0, check_after.output

    list_result = runner.invoke(app, ["skills", "list", "--path", str(ws)])
    assert list_result.exit_code == 0, list_result.output
    assert "marionette-testing" in list_result.output
    assert "my-skill" in list_result.output
    assert "core" in list_result.output
    assert "user" in list_result.output
    assert "✓" in list_result.output
    assert "Use when working on my skill" in list_result.output

    # Drift makes check fail with exit code 1; sync repairs it.
    (ws / ".agents" / "skills" / "marionette-testing" / "SKILL.md").write_text(
        "tampered\n", encoding="utf-8"
    )
    drift = runner.invoke(app, ["skills", "check", "--path", str(ws)])
    assert drift.exit_code == 1
    assert "Stale:" in drift.output
    assert runner.invoke(app, ["skills", "sync", "--path", str(ws)]).exit_code == 0
    assert runner.invoke(app, ["skills", "check", "--path", str(ws)]).exit_code == 0


def test_cli_skills_sync_exits_one_on_conflict(tmp_path: Path) -> None:
    ws = tmp_path / "conflict_ws"
    init_workspace(ws, role="robot", target_profile="humble-fortress")
    user_skill = ws / ".agents" / "skills" / "clash" / "SKILL.md"
    user_skill.parent.mkdir(parents=True)
    user_skill.write_text("---\nname: clash\ndescription: hi\n---\n\n# Clash\n", encoding="utf-8")
    conflicting = ws / ".claude" / "skills" / "clash" / "SKILL.md"
    conflicting.parent.mkdir(parents=True)
    conflicting.write_text("# hand-written\n", encoding="utf-8")

    result = runner.invoke(app, ["skills", "sync", "--path", str(ws)])
    assert result.exit_code == 1
    assert "Conflict:" in result.output
    assert conflicting.read_text(encoding="utf-8") == "# hand-written\n"

    conflicting.parent.joinpath("SKILL.md").unlink()
    conflicting.parent.rmdir()
    assert runner.invoke(app, ["skills", "sync", "--path", str(ws)]).exit_code == 0


def test_cli_console_safe_encoding_replaces_unencodable_chars() -> None:
    safe = cli_main._encode_console_safe("✓ café —", "cp1252")
    assert safe.encode("cp1252")
    assert "?" in safe
    assert cli_main._encode_console_safe("✓ café", "utf-8") == "✓ café"
