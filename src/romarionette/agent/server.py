"""Optional FastAPI server shell and QR pairing helper for the on-robot agent."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from romarionette.agent.safety import ControlLease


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


def create_agent_app(
    workspace_root: Path,
    *,
    profile: str = "sim",
    deadman_timeout_s: float = 0.2,
) -> Any:
    """Lazily import ``fastapi`` and build the optional on-robot agent ASGI app."""
    try:
        from fastapi import FastAPI
    except ImportError as exc:
        raise RuntimeError(
            "Install optional dependency: pip install 'romarionette[agent]'"
        ) from exc

    lease = ControlLease(deadman_timeout_s=deadman_timeout_s)
    app = FastAPI(title="RoMarionette Agent")

    @app.get("/health")
    def health() -> dict[str, object]:
        return {"status": "ok", "profile": profile, "state": lease.state}

    client_dist = workspace_root / ".marionette" / "client_dist"
    if client_dist.is_dir():
        try:
            from fastapi.staticfiles import StaticFiles
        except ImportError as exc:
            raise RuntimeError(
                "Install optional dependency: pip install 'romarionette[agent]'"
            ) from exc
        app.mount("/", StaticFiles(directory=str(client_dist), html=True), name="client")

    return app
