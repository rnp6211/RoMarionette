"""Runnable Python GCS client example using zero-dep MarionetteHttpClient."""

from __future__ import annotations

import os
from pathlib import Path

from romarionette.core.client_sdk import MarionetteHttpClient

_CONTRACT = Path(__file__).resolve().parent / "generated" / "marionette.contract.json"


def run_demo(agent_url: str | None = None) -> dict[str, object]:
    url = agent_url or os.environ.get("MARIONETTE_AGENT_URL", "http://localhost:8081")
    with MarionetteHttpClient(
        url,
        operator_id="python_gcs_operator",
        contract_path=_CONTRACT if _CONTRACT.is_file() else None,
    ) as client:
        assert client.verify_preflight_hash(), "Config SHA-256 mismatch with Agent!"
        assert client.acquire_lease()["ok"] is True
        client.start_heartbeat_loop()
        client.mission_command("ARM")
        client.send_cmd_vel(0.3, 0.0)
        telemetry = client.get_telemetry()
        client.mark_clip("python_gcs_demo")
        client.send_cmd_vel(0.0, 0.0)
        return telemetry


if __name__ == "__main__":
    print(run_demo())
