"""Client sample contract tests verifying role-scoped TS codegen and hash parity."""

from __future__ import annotations

import shutil
from pathlib import Path

from typer.testing import CliRunner

from romarionette.cli.main import app
from romarionette.core.workspace.codegen import (
    check_client_generated_freshness,
    compute_config_sha256,
)
from romarionette.core.workspace.schema import load_client_config, load_workspace_config

_EXAMPLES_ROOT = Path(__file__).resolve().parents[2]
runner = CliRunner()


def test_client_sample_sync_emits_only_ts_and_matches_contract_sha(tmp_path: Path) -> None:
    fleet_dir = tmp_path / "warehouse_fleet_sample"
    client_dir = tmp_path / "warehouse_client_sample"
    shutil.copytree(
        _EXAMPLES_ROOT / "warehouse_fleet_sample",
        fleet_dir,
        ignore=shutil.ignore_patterns(".marionette", "build", "install", "log"),
    )
    shutil.copytree(
        _EXAMPLES_ROOT / "warehouse_client_sample",
        client_dir,
        ignore=shutil.ignore_patterns(
            ".marionette", "build", "install", "log", "node_modules", "dist"
        ),
    )

    assert runner.invoke(app, ["sync", "--path", str(client_dir)]).exit_code == 0

    ts_dir = client_dir / "src" / "generated"
    generated_names = sorted(p.name for p in ts_dir.iterdir() if p.is_file())
    assert generated_names == [
        "marionette.client.ts",
        "marionette.contract.json",
        "marionette.types.ts",
    ]
    assert not (client_dir / ".marionette" / "generated").exists()

    client_cfg = load_client_config(client_dir / "marionette-client.yaml")
    robot_cfg = load_workspace_config(fleet_dir / "marionette.yaml")
    assert check_client_generated_freshness(client_cfg, client_dir) is True
    expected_sha = compute_config_sha256(robot_cfg)
    assert expected_sha in (ts_dir / "marionette.client.ts").read_text(encoding="utf-8")
