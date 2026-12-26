"""Zero-dependency stdlib HTTP client SDK for Python Marionette clients."""

from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path
from types import TracebackType
from typing import Any


class MarionetteHttpClient:
    """Stdlib-only client for ``romarionette agent`` / ``mock-agent`` control plane."""

    def __init__(
        self,
        base_url: str,
        operator_id: str,
        *,
        deadman_ms: int = 200,
        contract_path: Path | None = None,
        timeout_s: float = 5.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.operator_id = operator_id
        self.deadman_ms = int(deadman_ms)
        self.timeout_s = float(timeout_s)
        self.contract: dict[str, Any] = {}
        if contract_path is not None and contract_path.is_file():
            self.contract = json.loads(contract_path.read_text(encoding="utf-8"))
        self._hb_stop = threading.Event()
        self._hb_thread: threading.Thread | None = None

    def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            method=method,
            headers={"Content-Type": "application/json"} if data is not None else {},
        )
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            return dict(json.loads(resp.read().decode("utf-8")))

    def preflight(self) -> dict[str, Any]:
        return self._request("GET", "/preflight")

    def verify_preflight_hash(self) -> bool:
        expected = self.contract.get("config_sha256")
        if not expected:
            return True
        return bool(self.preflight().get("config_sha256") == expected)

    def acquire_lease(self) -> dict[str, Any]:
        return self._request(
            "POST",
            "/lease/acquire",
            {"operator_id": self.operator_id, "deadman_timeout_s": self.deadman_ms / 1000.0},
        )

    def release_lease(self) -> dict[str, Any]:
        self.stop_heartbeat_loop()
        return self._request("POST", "/lease/release", {"operator_id": self.operator_id})

    def heartbeat(self) -> dict[str, Any]:
        return self._request("POST", "/lease/heartbeat", {"operator_id": self.operator_id})

    def start_heartbeat_loop(self) -> None:
        self.stop_heartbeat_loop()
        interval = max(0.05, (self.deadman_ms / 1000.0) / 2.0)
        self._hb_stop.clear()

        def _loop() -> None:
            while not self._hb_stop.wait(interval):
                try:
                    self.heartbeat()
                except OSError:
                    return

        self._hb_thread = threading.Thread(target=_loop, daemon=True)
        self._hb_thread.start()

    def stop_heartbeat_loop(self) -> None:
        self._hb_stop.set()
        if self._hb_thread is not None:
            self._hb_thread.join(timeout=1.0)
            self._hb_thread = None

    def send_cmd_vel(self, vx: float, wz: float) -> dict[str, Any]:
        return self._request(
            "POST",
            "/cmd_vel",
            {"operator_id": self.operator_id, "vx": float(vx), "wz": float(wz)},
        )

    def mission_command(self, action: str, *, stage: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"operator_id": self.operator_id, "action": action}
        if stage is not None:
            body["stage"] = stage
        return self._request("POST", "/mission", body)

    def get_params(self) -> dict[str, Any]:
        return self._request("GET", "/params")

    def set_param(self, name: str, value: float) -> dict[str, Any]:
        return self._request(
            "POST",
            "/params",
            {"operator_id": self.operator_id, "name": name, "value": float(value)},
        )

    def get_telemetry(self) -> dict[str, Any]:
        return self._request("GET", "/telemetry")

    def mark_clip(self, label: str) -> dict[str, Any]:
        return self._request("POST", "/marker", {"operator_id": self.operator_id, "label": label})

    def trigger_estop(self) -> dict[str, Any]:
        self.stop_heartbeat_loop()
        return self._request("POST", "/estop", {"operator_id": self.operator_id})

    def reset_estop(self) -> dict[str, Any]:
        return self._request("POST", "/estop/reset", {"operator_id": self.operator_id})

    def __enter__(self) -> MarionetteHttpClient:  # noqa: PYI034
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.stop_heartbeat_loop()
        try:
            self.send_cmd_vel(0.0, 0.0)
            self.release_lease()
        except OSError:
            pass


__all__ = ["MarionetteHttpClient"]
