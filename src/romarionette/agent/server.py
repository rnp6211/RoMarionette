"""Optional FastAPI HTTP + WebSocket server and QR pairing helper for the on-robot agent."""

import asyncio
import io
import time
from pathlib import Path
from typing import Any

from romarionette.agent.protocol import (
    AgentProtocolHandler,
    decode_frame,
    encode_frame,
    render_vision_preview_svg,
)
from romarionette.core.artifacts.recorder import load_recorded_events
from romarionette.core.sim.chaos.agent_chaos import AgentLinkChaosConfig
from romarionette.core.workspace.codegen import compute_config_sha256
from romarionette.core.workspace.schema import load_workspace_config
from romarionette.core.workspace.workspace import run_doctor


def _ascii_url_box(url: str) -> str:
    """Render a clean ASCII box fallback containing ``url``."""
    inner = f" {url} "
    border = "+" + "-" * len(inner) + "+"
    return f"{border}\n|{inner}|\n{border}"


def format_agent_qr(url: str) -> str:
    """Render a terminal QR code for ``url`` if ``qrcode`` is installed, else an ASCII box."""
    try:
        import qrcode
    except ImportError:
        return _ascii_url_box(url)

    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.make(fit=True)
    buffer = io.StringIO()
    qr.print_ascii(out=buffer, invert=True)
    rendered = buffer.getvalue().rstrip()
    if not rendered:
        return _ascii_url_box(url)
    return f"{rendered}\n{url}"


def _build_handler(
    workspace_root: Path,
    *,
    profile: str,
    deadman_timeout_s: float,
    bag_path: Path | None,
) -> AgentProtocolHandler:
    project = workspace_root.name
    config_sha256 = ""
    odom_topic = "/odom"
    cmd_vel_topic = "/cmd_vel"
    allowed_topics: dict[str, str] = {}
    manifest_path = workspace_root / "marionette.yaml"
    if manifest_path.is_file():
        cfg = load_workspace_config(manifest_path)
        project = cfg.project
        config_sha256 = compute_config_sha256(cfg)
        odom_topic = cfg.topics.get("odom", "/odom")
        cmd_vel_topic = cfg.topics.get("cmd_vel", "/cmd_vel")
        for topic_name in cfg.topics.values():
            allowed_topics.setdefault(topic_name, "unknown")
        for topic_name in cfg.readiness.topics:
            allowed_topics.setdefault(topic_name, "unknown")
        for sub in cfg.subsystems.values():
            for topic_name in sub.outputs:
                allowed_topics.setdefault(topic_name, "unknown")

    gateway = None
    if profile in {"sim", "hw"}:
        try:
            from romarionette.agent.ros_gateway import LiveRos2AgentGateway

            gateway = LiveRos2AgentGateway(odom_topic=odom_topic, cmd_vel_topic=cmd_vel_topic)
        except (ImportError, RuntimeError):
            gateway = None

    doctor_checks = [
        {"name": c.name, "ok": c.ok, "detail": c.detail}
        for c in run_doctor(workspace_root, profile=profile)
    ]
    bag_events = load_recorded_events(bag_path) if bag_path is not None else ()
    return AgentProtocolHandler(
        project=project,
        profile=profile,
        config_sha256=config_sha256,
        deadman_timeout_s=deadman_timeout_s,
        bag_events=bag_events,
        doctor_checks=doctor_checks,
        gateway=gateway,
        allowed_topics=allowed_topics or None,
    )


def create_agent_app(
    workspace_root: Path,
    *,
    profile: str = "sim",
    deadman_timeout_s: float = 0.2,
    bag_path: Path | None = None,
    client_dist_dir: Path | None = None,
    chaos_config: AgentLinkChaosConfig | None = None,
) -> Any:
    """Lazily import ``fastapi`` and build the optional HTTP + WebSocket agent ASGI app."""
    try:
        from fastapi import FastAPI, HTTPException, Response, WebSocket, WebSocketDisconnect
        from fastapi.middleware.cors import CORSMiddleware
    except ImportError as exc:
        raise RuntimeError(
            "Install optional dependency: pip install 'romarionette[agent]'"
        ) from exc

    from romarionette.agent.ros_gateway import TopicThrottle
    from romarionette.core.sim.chaos import child_rng, should_drop_ws_frame

    chaos_epoch_s = time.monotonic()
    chaos_rng = child_rng(chaos_config.seed, "agent_link") if chaos_config is not None else None

    preview_throttle = TopicThrottle(max_hz=2.0)
    cached_preview_svg: dict[str, str] = {"svg": ""}

    handler = _build_handler(
        workspace_root,
        profile=profile,
        deadman_timeout_s=deadman_timeout_s,
        bag_path=bag_path,
    )
    app = FastAPI(title="RoMarionette Agent")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health")
    def health() -> dict[str, object]:
        return {"status": "ok", "profile": profile, "state": handler.mock.lease.state}

    @app.get("/preflight")
    def preflight() -> dict[str, object]:
        return handler.preflight_info()

    @app.get("/telemetry")
    def telemetry() -> dict[str, object]:
        return handler.telemetry(time.monotonic())

    @app.get("/topics")
    def list_topics() -> dict[str, object]:
        return {"topics": handler.topic_registry.list_topics()}

    @app.get("/topics/latest")
    def topic_latest(topic: str) -> dict[str, object]:
        if topic not in handler.topic_registry.allowlist:
            raise HTTPException(status_code=403, detail=f"Topic {topic!r} is not allowlisted.")
        if handler.topic_registry.allowlist[topic] in {
            "sensor_msgs/msg/Image",
            "sensor_msgs/msg/PointCloud2",
            "sensor_msgs/Image",
            "sensor_msgs/PointCloud2",
        }:
            raise HTTPException(status_code=403, detail=f"Raw stream topic {topic!r} is blocked.")
        return {"topic": topic, "sample": handler.topic_registry.get_latest(topic)}

    @app.get("/vision/preview.svg")
    def vision_preview_svg() -> Response:
        now = time.monotonic()
        if not cached_preview_svg["svg"] or preview_throttle.should_forward(now, 1):
            cached_preview_svg["svg"] = render_vision_preview_svg(handler, now)
        return Response(
            content=cached_preview_svg["svg"],
            media_type="image/svg+xml",
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/lease/acquire")
    def lease_acquire(payload: dict[str, Any]) -> dict[str, Any]:
        return handler.handle_message(
            {"type": "acquire_lease", **payload},
            now=time.monotonic(),
        )

    @app.post("/lease/release")
    def lease_release(payload: dict[str, Any]) -> dict[str, Any]:
        return handler.handle_message(
            {"type": "release_lease", **payload},
            now=time.monotonic(),
        )

    @app.post("/lease/heartbeat")
    def lease_heartbeat(payload: dict[str, Any]) -> dict[str, Any]:
        return handler.handle_message(
            {"type": "heartbeat", **payload},
            now=time.monotonic(),
        )

    @app.post("/cmd_vel")
    def cmd_vel(payload: dict[str, Any]) -> dict[str, Any]:
        return handler.handle_message(
            {"type": "cmd_vel", **payload},
            now=time.monotonic(),
        )

    @app.post("/estop")
    def estop(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        return handler.handle_message(
            {"type": "estop", **(payload or {})},
            now=time.monotonic(),
        )

    @app.post("/estop/reset")
    def estop_reset(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        return handler.handle_message(
            {"type": "reset_estop", **(payload or {})},
            now=time.monotonic(),
        )

    @app.post("/marker")
    def marker(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        return handler.handle_message(
            {"type": "mark_clip", **(payload or {})},
            now=time.monotonic(),
        )

    @app.get("/params")
    def get_params() -> dict[str, Any]:
        return handler.handle_message({"type": "get_params"}, now=time.monotonic())

    @app.post("/params")
    def set_param(payload: dict[str, Any]) -> dict[str, Any]:
        return handler.handle_message({"type": "set_param", **payload}, now=time.monotonic())

    @app.post("/mission")
    def mission(payload: dict[str, Any]) -> dict[str, Any]:
        return handler.handle_message({"type": "mission_command", **payload}, now=time.monotonic())

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await websocket.accept()
        handler.active_subscribers += 1
        bound_operator: str | None = None
        push_task: asyncio.Task[None] | None = None

        async def _telemetry_loop(hz: float) -> None:
            interval = 1.0 / max(0.5, min(hz, 60.0))
            try:
                while True:
                    handler.tick_deadman(time.monotonic())
                    payload = {"type": "telemetry", **handler.telemetry(time.monotonic())}
                    await websocket.send_text(str(encode_frame(payload, binary=False)))
                    await asyncio.sleep(interval)
            except (asyncio.CancelledError, WebSocketDisconnect):
                return

        async def _watchdog_loop() -> None:
            try:
                while True:
                    handler.tick_deadman(time.monotonic())
                    await asyncio.sleep(0.05)
            except asyncio.CancelledError:
                return

        watchdog_task = asyncio.create_task(_watchdog_loop())
        try:
            while True:
                incoming = await websocket.receive()
                if incoming.get("type") == "websocket.disconnect":
                    break
                is_binary = incoming.get("bytes") is not None
                raw_payload = incoming.get("bytes") if is_binary else incoming.get("text")
                if raw_payload is None:
                    continue
                msg = decode_frame(raw_payload)
                if msg.get("operator_id"):
                    bound_operator = str(msg["operator_id"])
                msg_type = str(msg.get("type", ""))
                if chaos_config is not None and chaos_rng is not None:
                    now_rel = time.monotonic()
                    disconnect_now, drop_msg = should_drop_ws_frame(
                        chaos_config,
                        chaos_rng,
                        now_rel,
                        chaos_epoch_s,
                        msg_type,
                    )
                    if disconnect_now:
                        handler.on_operator_disconnect(
                            bound_operator or handler.mock.lease.holder_id,
                            now=now_rel,
                        )
                        await websocket.close(code=1011, reason="chaos_disconnect")
                        break
                    if drop_msg:
                        continue
                    if chaos_config.delay_ms > 0.0:
                        await asyncio.sleep(chaos_config.delay_ms / 1000.0)

                if not is_binary and msg_type == "subscribe_telemetry":
                    if push_task is not None:
                        push_task.cancel()
                    hz = float(msg.get("hz", 10.0))
                    push_task = asyncio.create_task(_telemetry_loop(hz))
                    resp = {"ok": True, "type": "subscribed", "hz": hz}
                elif not is_binary and msg_type == "unsubscribe_telemetry":
                    if push_task is not None:
                        push_task.cancel()
                        push_task = None
                    resp = {"ok": True, "type": "unsubscribed"}
                else:
                    resp = handler.handle_message(msg, now=time.monotonic())

                if is_binary:
                    raw = encode_frame(resp, binary=True)
                    assert isinstance(raw, bytes)
                    await websocket.send_bytes(raw)
                else:
                    await websocket.send_text(str(encode_frame(resp, binary=False)))

                if (
                    chaos_config is not None
                    and chaos_rng is not None
                    and msg_type not in {"subscribe_telemetry", "unsubscribe_telemetry"}
                    and chaos_config.duplicate_rate > 0.0
                    and chaos_rng.random() < chaos_config.duplicate_rate
                ):
                    dup_resp = handler.handle_message(msg, now=time.monotonic())
                    if is_binary:
                        dup_raw = encode_frame(dup_resp, binary=True)
                        assert isinstance(dup_raw, bytes)
                        await websocket.send_bytes(dup_raw)
                    else:
                        await websocket.send_text(str(encode_frame(dup_resp, binary=False)))
        except WebSocketDisconnect:
            pass
        finally:
            watchdog_task.cancel()
            try:
                await watchdog_task
            except asyncio.CancelledError:
                pass
            if push_task is not None:
                push_task.cancel()
                try:
                    await push_task
                except asyncio.CancelledError:
                    pass
            handler.on_operator_disconnect(bound_operator, now=time.monotonic())
            handler.active_subscribers = max(0, handler.active_subscribers - 1)

    static_dir = client_dist_dir or (workspace_root / ".marionette" / "client_dist")
    if client_dist_dir is not None:
        static_dir.mkdir(parents=True, exist_ok=True)
    if static_dir.is_dir():
        try:
            from fastapi.staticfiles import StaticFiles
        except ImportError as exc:
            raise RuntimeError(
                "Install optional dependency: pip install 'romarionette[agent]'"
            ) from exc

        @app.middleware("http")
        async def _no_store_pwa(request: Any, call_next: Any) -> Any:
            response = await call_next(request)
            if request.url.path == "/" or request.url.path.endswith((".html", ".js", ".css")):
                response.headers["Cache-Control"] = "no-store"
            return response

        app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="client")

    return app


def serve_agent(app: Any, *, host: str = "0.0.0.0", port: int = 8081) -> None:
    """Lazily import ``uvicorn`` and serve the agent ASGI app."""
    try:
        import uvicorn
    except ImportError as exc:
        raise RuntimeError(
            "Install optional dependency: pip install 'romarionette[agent]'"
        ) from exc
    uvicorn.run(app, host=host, port=port)


__all__ = ["create_agent_app", "format_agent_qr", "serve_agent"]
