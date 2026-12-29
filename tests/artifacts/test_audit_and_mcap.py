"""Anti-false-positive TDD tests for B6 (audit throttled logging) and D1 (optional mcap)."""

from __future__ import annotations

from pathlib import Path

import pytest

from romarionette.core.artifacts.recorder import RecordedEvent, RollingRingBuffer, load_mcap_events
from romarionette.core.workspace.audit import audit_workspace
from romarionette.core.workspace.schema import MarionetteConfig


def _minimal_cfg() -> MarionetteConfig:
    return MarionetteConfig.model_validate(
        {
            "version": 1,
            "project": "audit_demo",
            "target": {
                "profile": "humble-fortress",
                "ubuntu": "22.04",
                "ros_distro": "humble",
                "gazebo": "fortress",
            },
        }
    )


def test_audit_flags_unthrottled_callback_log_and_allows_throttled_or_error(
    tmp_path: Path,
) -> None:
    src = tmp_path / "src" / "demo_pkg"
    src.mkdir(parents=True)
    (src / "node.py").write_text(
        """class DemoNode:
    def __init__(self):
        self.create_subscription(object, "/odom", self._on_odom, 10)
    def _on_odom(self, msg):
        self.get_logger().info("tick")
        self.get_logger().info("ok", throttle_duration_sec=2.0)
        self.get_logger().error("boom")
""",
        encoding="utf-8",
    )
    violations = audit_workspace(tmp_path, _minimal_cfg())
    hits = [v for v in violations if v.rule == "unthrottled_callback_log"]
    assert len(hits) == 1
    assert hits[0].line == 5


def test_recorder_flush_mcap_fallback_and_strict_mode(tmp_path: Path) -> None:
    buf = RollingRingBuffer(window_s=5.0)
    buf.push(RecordedEvent(sim_time=1.0, topic="/odom", payload={"x": 1.0}))
    target = tmp_path / "clip.mcap"

    written = buf.flush_mcap(target, strict=False)
    assert written.is_file()
    loaded = load_mcap_events(written)
    assert len(loaded) == 1
    assert loaded[0].topic == "/odom"
    assert loaded[0].payload == {"x": 1.0}

    try:
        import mcap  # noqa: F401
    except ImportError:
        with pytest.raises(RuntimeError):
            buf.flush_mcap(tmp_path / "strict.mcap", strict=True)
