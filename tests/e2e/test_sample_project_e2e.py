"""Full-system Marionette readiness suite exercising the warehouse_fleet & client samples."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from typer.testing import CliRunner

from romarionette.agent.mock_agent import MockAgent
from romarionette.agent.safety import SafetyState
from romarionette.cli.main import app
from romarionette.core.workspace.codegen import (
    check_generated_freshness,
    compute_config_sha256,
    generate_ts_bindings,
)
from romarionette.core.workspace.exporter import verify_model_sha256
from romarionette.core.workspace.schema import load_client_config, load_workspace_config

_REPO_ROOT = Path(__file__).resolve().parents[2]
_FLEET_SAMPLE = _REPO_ROOT / "examples" / "warehouse_fleet_sample"
_CLIENT_SAMPLE = _REPO_ROOT / "examples" / "warehouse_client_sample"

runner = CliRunner()


def test_sample_project_full_marionette_readiness(tmp_path: Path) -> None:
    fleet_dir = tmp_path / "warehouse_fleet_sample"
    client_dir = tmp_path / "warehouse_client_sample"
    shutil.copytree(
        _FLEET_SAMPLE,
        fleet_dir,
        ignore=shutil.ignore_patterns(".marionette", "build", "install", "log"),
    )
    shutil.copytree(
        _CLIENT_SAMPLE,
        client_dir,
        ignore=shutil.ignore_patterns(
            ".marionette", "build", "install", "log", "node_modules", "dist"
        ),
    )

    # 1. Init (idempotent patchers), ready --ci, sync, doctor, and SSoT freshness.
    res_init = runner.invoke(app, ["init", "--path", str(fleet_dir)])
    assert res_init.exit_code == 0, res_init.stdout

    res_ready = runner.invoke(app, ["ready", "--ci", "--path", str(fleet_dir)])
    assert res_ready.exit_code == 0, res_ready.stdout

    cfg = load_workspace_config(fleet_dir / "marionette.yaml")
    assert check_generated_freshness(cfg, fleet_dir) is True

    gen_dir = fleet_dir / ".marionette" / "generated"
    for expected in (
        "marionette_runtime.yaml",
        "marionette_topics.py",
        "marionette_config.h",
    ):
        assert (gen_dir / expected).is_file(), f"Missing generated file: {expected}"
    assert not (gen_dir / "marionette.types.ts").exists()
    assert not (gen_dir / "marionette.client.ts").exists()

    # 2. Static audit passes cleanly on the sample workspace.
    res_audit = runner.invoke(app, ["audit", "--path", str(fleet_dir)])
    assert res_audit.exit_code == 0, res_audit.stdout

    # 3. Contract coverage passes (4 contracts covered at or below required_tier).
    res_cov = runner.invoke(app, ["coverage", "--path", str(fleet_dir)])
    assert res_cov.exit_code == 0, res_cov.stdout

    # 4. Real pytest execution orders by (wave, priority, nodeid) and filters by --marionette-tier.
    proc_all = subprocess.run(
        [sys.executable, "-m", "pytest", str(fleet_dir / "tests"), "-q"],
        cwd=fleet_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_all.returncode == 0, proc_all.stdout + proc_all.stderr
    assert "8 passed" in proc_all.stdout

    proc_t1 = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            str(fleet_dir / "tests"),
            "--marionette-tier",
            "1",
            "--collect-only",
            "-q",
        ],
        cwd=fleet_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_t1.returncode == 0, proc_t1.stdout + proc_t1.stderr
    assert "test_beacon_occlusion_merge" in proc_t1.stdout
    assert "test_beacon_tracker_stability" in proc_t1.stdout
    assert "test_approach_dock_zone" not in proc_t1.stdout

    # 5. Replay reads the recorded clip and displays /marionette/marker.
    res_replay = runner.invoke(app, ["replay", str(fleet_dir / "recordings" / "beacon_clip.jsonl")])
    assert res_replay.exit_code == 0, res_replay.stdout
    assert "/marionette/marker" in res_replay.stdout

    # 6. Model SHA-256 verification and docker/bundle exports.
    import hashlib

    model_cfg = cfg.models["beacon_detector"]
    model_file = fleet_dir / model_cfg.path
    actual_sha = hashlib.sha256(model_file.read_bytes()).hexdigest()
    assert verify_model_sha256(model_file, actual_sha) is True

    export_dir = tmp_path / "exports"
    res_docker = runner.invoke(
        app,
        [
            "export",
            "--robot",
            "rover_alpha",
            "--format",
            "docker",
            "--output",
            str(export_dir),
            "--path",
            str(fleet_dir),
        ],
    )
    assert res_docker.exit_code == 0, res_docker.stdout
    assert (export_dir / "rover_alpha" / "Dockerfile.hw").is_file()
    assert (export_dir / "rover_alpha" / "docker-compose.hw.yml").is_file()

    res_bundle = runner.invoke(
        app,
        [
            "export",
            "--robot",
            "rover_beta",
            "--format",
            "bundle",
            "--output",
            str(export_dir),
            "--path",
            str(fleet_dir),
        ],
    )
    assert res_bundle.exit_code == 0, res_bundle.stdout
    assert (export_dir / "rover_beta" / "rover_beta.tar.gz").is_file()
    assert (export_dir / "rover_beta" / "romarionette-rover_beta.service").is_file()

    # 7. Atomic SSH deploy dry-run.
    res_deploy = runner.invoke(
        app,
        [
            "deploy",
            "--robot",
            "rover_beta",
            "--host",
            "10.0.0.2",
            "--dry-run",
            "--path",
            str(fleet_dir),
        ],
    )
    assert res_deploy.exit_code == 0, res_deploy.stdout
    assert "10.0.0.2" in res_deploy.stdout

    # 8. Agent dry-run and mock-agent CLI checks.
    res_agent = runner.invoke(app, ["agent", "--dry-run", "--path", str(fleet_dir)])
    assert res_agent.exit_code == 0, res_agent.stdout

    res_mock = runner.invoke(app, ["mock-agent", "--ticks", "2"])
    assert res_mock.exit_code == 0, res_mock.stdout

    # 9. Companion Client E2E workflow.
    client_cfg = load_client_config(client_dir / "marionette-client.yaml")
    assert client_cfg.role == "client"
    contract_path = (client_dir / client_cfg.contract_source).resolve()
    assert contract_path == (fleet_dir / "marionette.yaml").resolve()

    ts_out = client_dir / client_cfg.generated_dir
    generate_ts_bindings(cfg, ts_out)
    types_ts = (ts_out / "marionette.types.ts").read_text(encoding="utf-8")
    client_ts = (ts_out / "marionette.client.ts").read_text(encoding="utf-8")
    assert compute_config_sha256(cfg) in types_ts
    assert '"rover_alpha"' in types_ts and '"rover_beta"' in types_ts
    assert "DEFAULT_DEADMAN_MS = 200" in client_ts

    assert (client_dir / "index.html").is_file()
    res_client_dev = runner.invoke(app, ["client", "dev", "--dry-run", "--path", str(client_dir)])
    assert res_client_dev.exit_code == 0, res_client_dev.stdout

    # 10. Client <-> MockAgent lease, dead-man switch, and Soft E-Stop lifecycle.
    mock = MockAgent(deadman_timeout_s=0.2)
    assert mock.send_cmd_vel("op_1", 0.5, 0.1, now=0.0) is False
    assert mock.lease.acquire("op_1", now=0.0) is True
    assert mock.lease.acquire("op_2", now=0.05) is False
    assert mock.send_cmd_vel("op_1", 0.5, 0.1, now=0.1) is True
    assert mock.send_cmd_vel("op_1", 0.5, 0.1, now=0.5) is False
    assert mock.lease.state == SafetyState.SAFE_IDLE
    assert mock.last_cmd_vel == (0.0, 0.0)
    mock.trigger_estop()
    assert mock.lease.state == SafetyState.E_STOP
    mock.lease.reset_estop()
    assert mock.lease.state == SafetyState.READ_ONLY
