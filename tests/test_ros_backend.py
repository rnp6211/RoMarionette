"""Unit tests for lazy Ros2SimBackend."""

from __future__ import annotations

import builtins
import sys

import pytest

from romarionette.core.ros_backend import Ros2SimBackend
from romarionette.core.schema import MarionetteConfig, TargetConfig


def _sample_config() -> MarionetteConfig:
    return MarionetteConfig(
        version=1,
        project="demo_bot",
        target=TargetConfig(
            profile="humble-fortress",
            ubuntu="22.04",
            ros_distro="humble",
            gazebo="fortress",
        ),
    )


def test_ros2_backend_raises_clear_error_without_rclpy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delitem(sys.modules, "rclpy", raising=False)
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "rclpy" or name.startswith("rclpy."):
            raise ImportError("No module named 'rclpy'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(RuntimeError, match="rclpy"):
        Ros2SimBackend(_sample_config())
