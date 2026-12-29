"""Interconnected Client <-> Live Fleet Agent integration test.

Skipped automatically unless ``MARIONETTE_AGENT_URL`` is set (e.g. inside ``ros-e2e``).
"""

from __future__ import annotations

import json
import os
import urllib.request
from pathlib import Path

import pytest

from romarionette.core.workspace.codegen import compute_config_sha256
from romarionette.core.workspace.schema import load_workspace_config

_FLEET_MANIFEST = Path(__file__).resolve().parents[2] / "warehouse_fleet_sample" / "marionette.yaml"


@pytest.mark.integration
def test_client_connects_to_live_fleet_agent_preflight_and_pwa() -> None:
    agent_url = os.environ.get("MARIONETTE_AGENT_URL", "").strip().rstrip("/")
    if not agent_url:
        pytest.skip("Set MARIONETTE_AGENT_URL to run interconnected live Client <-> Agent test.")

    expected_sha = compute_config_sha256(load_workspace_config(_FLEET_MANIFEST))

    with urllib.request.urlopen(f"{agent_url}/", timeout=5.0) as resp:
        assert resp.status == 200
        assert "Warehouse Fleet Marionette Client" in resp.read().decode("utf-8")

    with urllib.request.urlopen(f"{agent_url}/preflight", timeout=5.0) as resp:
        assert resp.status == 200
        data = json.loads(resp.read().decode("utf-8"))
        assert data["config_sha256"] == expected_sha
