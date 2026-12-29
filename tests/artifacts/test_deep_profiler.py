"""Unit tests for DeepProfilerManager and --marionette-profile option."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from romarionette.core.artifacts.profiler import DeepProfilerManager


class _FakeProcess:
    def __init__(self, output_path: Path) -> None:
        self._output_path = output_path
        self.signals: list[int] = []
        self.terminated = False
        self.killed = False

    def send_signal(self, sig: int) -> None:
        self.signals.append(sig)
        self._output_path.parent.mkdir(parents=True, exist_ok=True)
        self._output_path.write_text("<svg></svg>", encoding="utf-8")

    def terminate(self) -> None:
        self.terminated = True
        self._output_path.parent.mkdir(parents=True, exist_ok=True)
        self._output_path.write_text("<svg></svg>", encoding="utf-8")

    def wait(self, timeout: float | None = None) -> int:
        return 0

    def kill(self) -> None:
        self.killed = True


def test_deep_profiler_manager_records_skipped_when_tool_missing(tmp_path: Path) -> None:
    mgr = DeepProfilerManager(
        tmp_path,
        tool="py-spy",
        pids=[1234],
        which_fn=lambda _name: None,
    )
    assert mgr.start() is None
    status = mgr.stop()
    assert status["status"] == "skipped"
    assert "py-spy" in str(status["reason"])
    status_file = tmp_path / "profiles" / "deep_profile_status.json"
    assert status_file.is_file()
    assert json.loads(status_file.read_text(encoding="utf-8"))["status"] == "skipped"


def test_deep_profiler_manager_spawns_and_stops_cleanly(tmp_path: Path) -> None:
    spawned: list[list[str]] = []
    procs: list[_FakeProcess] = []

    def fake_popen(cmd: list[str], **_kwargs: Any) -> _FakeProcess:
        spawned.append(list(cmd))
        out_path = Path(cmd[cmd.index("--output") + 1])
        proc = _FakeProcess(out_path)
        procs.append(proc)
        return proc

    mgr = DeepProfilerManager(
        tmp_path,
        tool="py-spy",
        pids=[4321],
        which_fn=lambda name: f"/usr/bin/{name}",
        popen_factory=fake_popen,
    )
    output_path = mgr.start()
    assert output_path is not None
    assert spawned
    assert spawned[0][0] == "py-spy"
    assert "4321" in spawned[0]

    status = mgr.stop()
    assert status["status"] == "ok"
    assert len(procs) == 1
    assert procs[0].signals or procs[0].terminated
    assert output_path.is_file()


def test_deep_profiler_manager_handles_no_target_pids(tmp_path: Path) -> None:
    mgr = DeepProfilerManager(
        tmp_path,
        tool="py-spy",
        pids=[],
        which_fn=lambda name: f"/usr/bin/{name}",
    )
    assert mgr.start() is None
    status = mgr.stop()
    assert status["status"] == "skipped"
    assert "pid" in str(status["reason"]).lower()


def test_pytest_plugin_registers_marionette_profile_option(tmp_path: Path) -> None:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "--help"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert "--marionette-profile" in proc.stdout
