"""Contract and optional live-sim tests for warehouse_python_client_sample."""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from romarionette.cli.main import app
from romarionette.core.client.sdk import MarionetteHttpClient
from romarionette.core.workspace.codegen import check_client_generated_freshness
from romarionette.core.workspace.schema import load_client_config

_SAMPLE_ROOT = Path(__file__).resolve().parents[1]
_FLEET_ROOT = _SAMPLE_ROOT.parent / "warehouse_fleet_sample"
runner = CliRunner()


def test_python_client_sync_emits_only_contract_json(tmp_path: Path) -> None:
    fleet_dir = tmp_path / "warehouse_fleet_sample"
    client_dir = tmp_path / "warehouse_python_client_sample"
    shutil.copytree(
        _FLEET_ROOT,
        fleet_dir,
        ignore=shutil.ignore_patterns(".marionette", "build", "install", "log"),
    )
    shutil.copytree(
        _SAMPLE_ROOT,
        client_dir,
        ignore=shutil.ignore_patterns(".marionette", "__pycache__"),
    )

    res = runner.invoke(app, ["sync", "--path", str(client_dir)])
    assert res.exit_code == 0, res.stdout
    out_dir = client_dir / "src" / "generated"
    assert [p.name for p in out_dir.iterdir() if p.is_file()] == ["marionette.contract.json"]
    cfg = load_client_config(client_dir / "marionette-client.yaml")
    assert cfg.language == "python"
    assert check_client_generated_freshness(cfg, client_dir) is True


@pytest.mark.integration
def test_python_client_drives_live_gazebo_and_stops_on_estop() -> None:
    agent_url = os.environ.get("MARIONETTE_AGENT_URL", "").strip().rstrip("/")
    if not agent_url:
        pytest.skip("Set MARIONETTE_AGENT_URL to run live Python Client <-> Gazebo E2E.")

    with MarionetteHttpClient(agent_url, operator_id="python_e2e") as client:
        assert client.acquire_lease()["ok"] is True
        client.start_heartbeat_loop()
        before = float(client.get_telemetry()["pose"]["x"])
        for _ in range(15):
            client.send_cmd_vel(0.4, 0.0)
            time.sleep(0.1)
        after = float(client.get_telemetry()["pose"]["x"])
        assert after > before + 0.1, f"Expected rover_beta to advance ({before} -> {after})"
        assert client.trigger_estop()["lease"]["state"] == "E_STOP"
        client.reset_estop()
