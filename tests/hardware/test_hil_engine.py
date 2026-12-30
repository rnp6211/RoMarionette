"""Unit tests for manifest-wired HIL engine, config_sha256 handshake, artifacts, and diagnosis."""

from __future__ import annotations

import json
from pathlib import Path

from romarionette.core.artifacts.recorder import RecordedEvent
from romarionette.core.artifacts.reporter import RunSummary, diagnose_run
from romarionette.core.sim.chaos.network import NetworkFaultConfig
from romarionette.core.sim.hil import (
    FakeHilTransport,
    HilReplaySession,
    HilSessionConfig,
    write_hil_artifact_bundle,
)
from romarionette.core.workspace.schema import (
    MarionetteConfig,
    RobotConfig,
    RobotDeviceConfig,
    RobotHilConfig,
    TargetConfig,
)


def _sample_config() -> MarionetteConfig:
    return MarionetteConfig(
        version=1,
        project="hil_demo",
        target=TargetConfig(
            profile="humble-fortress",
            ubuntu="22.04",
            ros_distro="humble",
            gazebo="fortress",
        ),
        robots={
            "rover_alpha": RobotConfig(
                board="jetson-orin-nano",
                devices=[
                    RobotDeviceConfig(
                        path="/dev/ttyUSB0",
                        symlink="/dev/marionette_mcu",
                        baudrate=921600,
                    )
                ],
                hil=RobotHilConfig(
                    transport="udp",
                    host="127.0.0.1",
                    port=9123,
                    max_latency_ms=40.0,
                    verify_config_sha256=True,
                ),
            ),
        },
    )


def test_hil_session_config_hydrates_from_robot_manifest_and_env_override() -> None:
    cfg = _sample_config()
    resolved = HilSessionConfig.from_robot("rover_alpha", cfg, env={})
    assert resolved.transport == "udp"
    assert resolved.host == "127.0.0.1"
    assert resolved.port == 9123
    assert resolved.max_latency_ms == 40.0
    assert resolved.verify_config_sha256 is True
    assert resolved.is_loopback is True

    overridden = HilSessionConfig.from_robot(
        "rover_alpha",
        cfg,
        env={"MARIONETTE_MCU_HOST": "192.168.10.55", "MARIONETTE_MCU_PORT": "9999"},
    )
    assert overridden.host == "192.168.10.55"
    assert overridden.port == 9999
    assert overridden.is_loopback is False


def test_hil_config_sha256_handshake_match_and_mismatch_diagnosis(tmp_path: Path) -> None:
    expected_sha = "a" * 64
    ok_transport = FakeHilTransport(
        responses=[("reply", json.dumps({"config_sha256": expected_sha}).encode("utf-8"))]
    )
    ok_res = HilReplaySession(ok_transport, ()).verify_config_sha256(expected_sha)
    assert ok_res.matched is True
    assert ok_res.actual_sha256 == expected_sha

    bad_transport = FakeHilTransport(
        responses=[("reply", json.dumps({"config_sha256": "b" * 64}).encode("utf-8"))]
    )
    bad_res = HilReplaySession(bad_transport, ()).verify_config_sha256(expected_sha)
    assert bad_res.matched is False

    report = HilReplaySession(FakeHilTransport(), ()).run()
    bundle = write_hil_artifact_bundle(
        tmp_path / "hil_bad",
        "rover_alpha",
        report,
        is_loopback=True,
        handshake=bad_res,
        config_sha256=expected_sha,
    )
    diag = json.loads((bundle / "diagnosis.json").read_text(encoding="utf-8"))
    assert "HIL_CONFIG_MISMATCH" in diag["categories"]
    hil_rep = json.loads((bundle / "hil_report.json").read_text(encoding="utf-8"))
    assert hil_rep["is_loopback"] is True


def test_hil_replay_with_network_chaos_records_missed_deadlines_and_diagnosis(
    tmp_path: Path,
) -> None:
    events = [
        RecordedEvent(sim_time=0.0, topic="/cmd_vel", payload={"vx": 0.1}),
        RecordedEvent(sim_time=0.1, topic="/cmd_vel", payload={"vx": 0.2}),
    ]
    transport = FakeHilTransport(responses=[("ack", b"ok"), ("ack", b"ok")])
    chaos = NetworkFaultConfig(drop_rate=1.0, seed=7)
    report = HilReplaySession(
        transport,
        events,
        max_response_latency_ms=50.0,
        network_chaos=chaos,
    ).run()
    assert report.passed is False
    assert report.missed_deadlines == 2

    bundle = write_hil_artifact_bundle(
        tmp_path / "hil_drop",
        "rover_alpha",
        report,
        is_loopback=True,
    )
    diag = json.loads((bundle / "diagnosis.json").read_text(encoding="utf-8"))
    assert "HIL_DEADLINE_MISSED" in diag["categories"]
    assert (bundle / "report.html").is_file()
    assert (bundle / "timeline.jsonl").is_file()


def test_diagnose_run_classifies_hw_and_export_gate_failures() -> None:
    d_hw = diagnose_run(
        RunSummary(
            suite="hw_doctor",
            passed=False,
            git_commit="abc",
            failure_reason="Missing symlink(s): rover_alpha:/dev/marionette_mcu",
        ),
        [],
    )
    assert "HW_DEVICE_MISSING" in d_hw["categories"]

    d_gate = diagnose_run(
        RunSummary(
            suite="export",
            passed=False,
            git_commit="abc",
            failure_reason="Export blocked for robot 'rover_alpha': models_verified failed",
        ),
        [],
    )
    assert "EXPORT_GATE_FAILED" in d_gate["categories"]
