"""Docker Compose integration suite for the warehouse_fleet and client sample projects."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from romarionette.agent.server import create_agent_app
from romarionette.cli.main import app
from romarionette.core.artifacts.ledger import BaselineDiff, BenchmarkLedger
from romarionette.core.artifacts.profiler import TelemetrySample, evaluate_budgets
from romarionette.core.testing.orchestrator import TestRunConfig, run_test_session
from romarionette.core.workspace.codegen import (
    check_generated_freshness,
    compute_config_sha256,
)
from romarionette.core.workspace.schema import (
    PerformanceBudgetsConfig,
    load_workspace_config,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_FLEET_SAMPLE = _REPO_ROOT / "examples" / "warehouse_fleet_sample"
_CLIENT_SAMPLE = _REPO_ROOT / "examples" / "warehouse_client_sample"

runner = CliRunner()


def _copy_samples(tmp_path: Path) -> tuple[Path, Path]:
    fleet_dir = tmp_path / "warehouse_fleet_sample"
    client_dir = tmp_path / "warehouse_client_sample"
    shutil.copytree(
        _FLEET_SAMPLE,
        fleet_dir,
        ignore=shutil.ignore_patterns(
            ".marionette", "build", "install", "log", "node_modules", "dist"
        ),
    )
    shutil.copytree(
        _CLIENT_SAMPLE,
        client_dir,
        ignore=shutil.ignore_patterns(
            ".marionette", "build", "install", "log", "node_modules", "dist"
        ),
    )
    return fleet_dir, client_dir


@pytest.mark.integration
def test_examples_full_positive_lifecycle(tmp_path: Path) -> None:
    fleet_dir, client_dir = _copy_samples(tmp_path)

    for args in (
        ["init", "--path", str(fleet_dir)],
        ["ready", "--ci", "--path", str(fleet_dir)],
        ["audit", "--path", str(fleet_dir)],
        ["coverage", "--path", str(fleet_dir)],
        ["replay", str(fleet_dir / "recordings" / "beacon_clip.jsonl")],
        [
            "export",
            "--robot",
            "rover_alpha",
            "--format",
            "docker",
            "--output",
            str(tmp_path / "exports"),
            "--path",
            str(fleet_dir),
        ],
        [
            "export",
            "--robot",
            "rover_beta",
            "--format",
            "bundle",
            "--output",
            str(tmp_path / "exports"),
            "--path",
            str(fleet_dir),
        ],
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
        ["client", "dev", "--dry-run", "--path", str(client_dir)],
    ):
        res = runner.invoke(app, args)
        assert res.exit_code == 0, f"{args} failed:\n{res.stdout}"

    cfg = load_workspace_config(fleet_dir / "marionette.yaml")
    assert check_generated_freshness(cfg, fleet_dir) is True

    outcome = run_test_session(
        fleet_dir,
        cfg,
        TestRunConfig(output_dir=tmp_path / "artifacts", git_commit="e2e-test"),
    )
    assert outcome.exit_code == 0
    assert outcome.artifact_dir is not None
    for name in ("summary.json", "timeline.jsonl", "report.html", "junit.xml"):
        assert (outcome.artifact_dir / name).is_file()
    assert (
        len(BenchmarkLedger(fleet_dir / ".marionette" / "benchmark_ledger.jsonl").read_all()) == 1
    )


@pytest.mark.integration
def test_examples_negative_mutation_guards(tmp_path: Path) -> None:
    fleet_dir, _client_dir = _copy_samples(tmp_path)
    assert runner.invoke(app, ["init", "--path", str(fleet_dir)]).exit_code == 0
    assert runner.invoke(app, ["ready", "--ci", "--path", str(fleet_dir)]).exit_code == 0
    cfg = load_workspace_config(fleet_dir / "marionette.yaml")

    # 1. Inject time.sleep() -> audit MUST fail with wall-clock/sleep.
    tracker_py = (
        fleet_dir / "src" / "robot_1" / "beacon_vision" / "beacon_vision" / "beacon_tracker.py"
    )
    original_tracker = tracker_py.read_text(encoding="utf-8")
    tracker_py.write_text(original_tracker + "\nimport time\ntime.sleep(0.1)\n", encoding="utf-8")
    res_sleep = runner.invoke(app, ["audit", "--path", str(fleet_dir)])
    assert res_sleep.exit_code == 1
    assert "wall-clock/sleep" in res_sleep.stdout
    tracker_py.write_text(original_tracker, encoding="utf-8")

    # 2. Inject sim dependency in robot_1 -> audit MUST fail with package-boundary.
    pkg_xml = fleet_dir / "src" / "robot_1" / "beacon_vision" / "package.xml"
    original_pkg = pkg_xml.read_text(encoding="utf-8")
    pkg_xml.write_text(
        original_pkg.replace("</package>", "  <depend>ros_gz_sim</depend>\n</package>"),
        encoding="utf-8",
    )
    res_bound = runner.invoke(app, ["audit", "--path", str(fleet_dir)])
    assert res_bound.exit_code == 1
    assert "package-boundary" in res_bound.stdout
    pkg_xml.write_text(original_pkg, encoding="utf-8")

    # 3. Inject <mesh> inside <collision> -> audit MUST fail with sdf-collision-mesh.
    sdf_file = fleet_dir / "src" / "sim" / "warehouse_sim" / "worlds" / "warehouse_arena.sdf"
    original_sdf = sdf_file.read_text(encoding="utf-8")
    sdf_file.write_text(
        original_sdf.replace(
            "<sphere><radius>0.10</radius></sphere>",
            "<mesh><uri>model://bad.stl</uri></mesh>",
        ),
        encoding="utf-8",
    )
    res_sdf = runner.invoke(app, ["audit", "--path", str(fleet_dir)])
    assert res_sdf.exit_code == 1
    assert "sdf-collision-mesh" in res_sdf.stdout
    sdf_file.write_text(original_sdf, encoding="utf-8")

    # 4. Delete a @covers test file -> coverage MUST fail with [GAP].
    (fleet_dir / "tests" / "test_tier2_control.py").unlink()
    res_cov = runner.invoke(app, ["coverage", "--path", str(fleet_dir)])
    assert res_cov.exit_code == 1
    assert "[GAP]" in res_cov.stdout

    # 5. Mutate marionette.yaml without sync -> freshness check MUST return False.
    mutated_cfg = cfg.model_copy(
        update={"simulation": cfg.simulation.model_copy(update={"seed": 999})}
    )
    assert check_generated_freshness(mutated_cfg, fleet_dir) is False

    # 6. Budget breach check.
    breaches = evaluate_budgets(
        [TelemetrySample(sim_time=0.0, wall_time=0.0, stage="IDLE", rtf=0.1)],
        PerformanceBudgetsConfig(min_rtf=0.4),
    )
    assert len(breaches) == 1

    # 7. Baseline regression check against nominal_baseline.json.
    baseline = json.loads(
        (fleet_dir / "baselines" / "nominal_baseline.json").read_text(encoding="utf-8")
    )["metrics"]
    candidate = {"tier1_vision": {"sim_time_s": 4.0, "rtf_mean": 0.95}}
    diffs = BaselineDiff.compare(baseline, candidate)
    assert any(d.status == "regressed" for d in diffs)


@pytest.mark.integration
def test_examples_live_agent_http_and_websocket_e2e(tmp_path: Path) -> None:
    try:
        import msgpack
        from fastapi.testclient import TestClient
    except (ImportError, RuntimeError):
        pytest.skip("Optional [agent] extra (fastapi, httpx, msgpack) not installed")

    fleet_dir, _client_dir = _copy_samples(tmp_path)
    cfg = load_workspace_config(fleet_dir / "marionette.yaml")
    expected_sha = compute_config_sha256(cfg)

    built_dist = tmp_path / "built_client_dist"
    built_dist.mkdir(parents=True, exist_ok=True)
    (built_dist / "index.html").write_text(
        "<!doctype html><html><body>PWA</body></html>\n", encoding="utf-8"
    )
    (built_dist / "app.js").write_text("// built client\n", encoding="utf-8")

    asgi_app = create_agent_app(
        fleet_dir,
        profile="mock",
        bag_path=fleet_dir / "recordings" / "beacon_clip.jsonl",
        client_dist_dir=built_dist,
    )
    with TestClient(asgi_app) as client:
        # Static PWA + Cache-Control: no-store
        root_resp = client.get("/")
        assert root_resp.status_code == 200
        assert "no-store" in root_resp.headers.get("cache-control", "")
        assert client.get("/app.js").status_code == 200

        # Health & Pre-Flight config hash parity
        assert client.get("/health").json()["state"] == "READ_ONLY"
        assert client.get("/preflight").json()["config_sha256"] == expected_sha

        # WebSocket JSON text frames
        with client.websocket_connect("/ws") as ws:
            ws.send_text(json.dumps({"type": "acquire_lease", "operator_id": "op1"}))
            assert json.loads(ws.receive_text())["ok"] is True

            ws.send_text(json.dumps({"type": "acquire_lease", "operator_id": "op2"}))
            assert json.loads(ws.receive_text())["ok"] is False

            ws.send_text(
                json.dumps({"type": "cmd_vel", "operator_id": "op1", "vx": 9.0, "wz": 0.0})
            )
            cmd_resp = json.loads(ws.receive_text())
            assert cmd_resp["ok"] is True
            assert cmd_resp["last_cmd_vel"][0] == 1.5

            ws.send_text(json.dumps({"type": "get_telemetry"}))
            tel = json.loads(ws.receive_text())
            assert tel["ok"] is True
            assert tel["telemetry"]["topic"] == "/clock"

            # Binary MessagePack frame round-trip
            ws.send_bytes(msgpack.packb({"type": "preflight"}, use_bin_type=True))
            mp_resp = msgpack.unpackb(ws.receive_bytes(), raw=False)
            assert mp_resp["ok"] is True
            assert mp_resp["preflight"]["config_sha256"] == expected_sha

            ws.send_text(json.dumps({"type": "estop"}))
            assert json.loads(ws.receive_text())["lease"]["state"] == "E_STOP"

            ws.send_text(json.dumps({"type": "reset_estop"}))
            assert json.loads(ws.receive_text())["lease"]["state"] == "READ_ONLY"
