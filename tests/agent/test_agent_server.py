"""Unit tests for the agent ROS topic throttle and optional FastAPI server shell."""

from __future__ import annotations

import builtins
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from romarionette.agent.ros_gateway import TopicThrottle
from romarionette.agent.safety import SafetyState
from romarionette.agent.server import create_agent_app, format_agent_qr


def test_importing_agent_gateway_and_server_defers_optional_deps() -> None:
    assert "fastapi" not in sys.modules
    assert "msgpack" not in sys.modules
    assert "qrcode" not in sys.modules


def test_topic_throttle_suppresses_when_zero_subscribers() -> None:
    throttle = TopicThrottle(max_hz=10.0)

    assert throttle.should_forward(0.0, 0) is False
    assert throttle.should_forward(0.5, -2) is False
    # Prior suppressed messages must not block the first message once a subscriber arrives.
    assert throttle.should_forward(0.55, 1) is True


def test_topic_throttle_rate_limits_and_validates_hz() -> None:
    with pytest.raises(ValueError, match="max_hz"):
        TopicThrottle(max_hz=0.0)
    with pytest.raises(ValueError, match="max_hz"):
        TopicThrottle(max_hz=-5.0)

    throttle = TopicThrottle(max_hz=10.0)
    assert throttle.should_forward(0.0, 1) is True
    assert throttle.should_forward(0.05, 1) is False
    assert throttle.should_forward(0.099, 1) is False
    assert throttle.should_forward(0.1, 1) is True
    assert throttle.should_forward(0.15, 2) is False
    assert throttle.should_forward(0.2, 2) is True
    assert throttle.should_forward(0.3, 2) is True


def test_format_agent_qr_fallback_contains_url(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = builtins.__import__

    def _block_qrcode(
        name: str,
        globals_: dict[str, Any] | None = None,
        locals_: dict[str, Any] | None = None,
        fromlist: tuple[str, ...] = (),
        level: int = 0,
    ) -> Any:
        if name == "qrcode" or name.startswith("qrcode."):
            raise ModuleNotFoundError("No module named 'qrcode'", name="qrcode")
        return real_import(name, globals_, locals_, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", _block_qrcode)

    url = "http://192.168.1.42:8765"
    rendered = format_agent_qr(url)
    assert url in rendered
    assert "+" in rendered and "|" in rendered


def test_format_agent_qr_uses_qrcode_when_available(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeQRCode:
        def __init__(self, *, border: int = 1) -> None:
            self.border = border
            self.data: list[str] = []

        def add_data(self, value: str) -> None:
            self.data.append(value)

        def make(self, *, fit: bool = True) -> None:
            assert fit is True

        def print_ascii(self, *, out: Any, invert: bool = True) -> None:
            assert invert is True
            out.write("## ##\n # # \n## ##\n")

    fake_qrcode = types.ModuleType("qrcode")
    fake_qrcode.QRCode = _FakeQRCode  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "qrcode", fake_qrcode)

    url = "http://10.0.0.5:8765"
    rendered = format_agent_qr(url)
    assert "## ##" in rendered
    assert url in rendered


def test_create_agent_app_raises_clear_runtime_error_when_fastapi_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_import = builtins.__import__

    def _block_fastapi(
        name: str,
        globals_: dict[str, Any] | None = None,
        locals_: dict[str, Any] | None = None,
        fromlist: tuple[str, ...] = (),
        level: int = 0,
    ) -> Any:
        if name == "fastapi" or name.startswith("fastapi."):
            raise ModuleNotFoundError("No module named 'fastapi'", name="fastapi")
        return real_import(name, globals_, locals_, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", _block_fastapi)

    with pytest.raises(RuntimeError, match=r"romarionette\[agent\]"):
        create_agent_app(tmp_path)


def test_create_agent_app_registers_health_and_mounts_static_when_present(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeStaticFiles:
        def __init__(self, *, directory: str, html: bool = False) -> None:
            self.directory = directory
            self.html = html

    class _FakeFastAPI:
        def __init__(self, *, title: str = "") -> None:
            self.title = title
            self.routes: dict[str, Any] = {}
            self.mounts: list[tuple[str, Any, str]] = []
            self.middlewares: list[Any] = []

        def add_middleware(self, cls: Any, **kwargs: Any) -> None:
            self.middlewares.append((cls, kwargs))

        def middleware(self, kind: str) -> Any:
            return lambda fn: fn

        def get(self, path: str) -> Any:
            def _decorator(fn: Any) -> Any:
                self.routes[path] = fn
                return fn

            return _decorator

        def post(self, path: str) -> Any:
            return self.get(path)

        def websocket(self, path: str) -> Any:
            return self.get(path)

        def mount(self, path: str, app: Any, *, name: str = "") -> None:
            self.mounts.append((path, app, name))

    fake_fastapi = types.ModuleType("fastapi")
    fake_fastapi.FastAPI = _FakeFastAPI  # type: ignore[attr-defined]
    fake_fastapi.HTTPException = Exception  # type: ignore[attr-defined]
    fake_fastapi.Response = object  # type: ignore[attr-defined]
    fake_fastapi.WebSocket = object  # type: ignore[attr-defined]
    fake_fastapi.WebSocketDisconnect = RuntimeError  # type: ignore[attr-defined]
    fake_cors = types.ModuleType("fastapi.middleware.cors")
    fake_cors.CORSMiddleware = object  # type: ignore[attr-defined]
    fake_staticfiles = types.ModuleType("fastapi.staticfiles")
    fake_staticfiles.StaticFiles = _FakeStaticFiles  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "fastapi", fake_fastapi)
    monkeypatch.setitem(sys.modules, "fastapi.middleware.cors", fake_cors)
    monkeypatch.setitem(sys.modules, "fastapi.staticfiles", fake_staticfiles)

    app_without_dist = create_agent_app(tmp_path, profile="sim", deadman_timeout_s=0.3)
    assert "/health" in app_without_dist.routes
    assert "/preflight" in app_without_dist.routes
    assert "/ws" in app_without_dist.routes
    assert app_without_dist.routes["/health"]() == {
        "status": "ok",
        "profile": "sim",
        "state": SafetyState.READ_ONLY,
    }
    assert app_without_dist.mounts == []

    client_dist = tmp_path / ".marionette" / "client_dist"
    client_dist.mkdir(parents=True)
    app_with_dist = create_agent_app(tmp_path, profile="robot")
    assert len(app_with_dist.mounts) == 1
    mount_path, static_app, mount_name = app_with_dist.mounts[0]
    assert mount_path == "/"
    assert mount_name == "client"
    assert isinstance(static_app, _FakeStaticFiles)
    assert static_app.directory == str(client_dist)
    assert static_app.html is True


def test_cli_mock_agent_accepts_client_dist_option(tmp_path: Path) -> None:
    from unittest.mock import patch

    from typer.testing import CliRunner

    from romarionette.cli.main import app

    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    (dist_dir / "index.html").write_text("<html>pwa</html>", encoding="utf-8")

    with (
        patch("romarionette.cli.agent.create_agent_app") as mock_create,
        patch("romarionette.cli.agent.serve_agent"),
    ):
        result = CliRunner().invoke(
            app,
            [
                "mock-agent",
                "--serve",
                "--path",
                str(tmp_path),
                "--client-dist",
                str(dist_dir),
            ],
        )
    assert result.exit_code == 0
    assert mock_create.call_args.kwargs["client_dist_dir"] == dist_dir
