"""Unit tests for audit_client_workspace()."""

from __future__ import annotations

from pathlib import Path

from romarionette.core.workspace.audit import audit_client_workspace
from romarionette.core.workspace.schema import MarionetteClientConfig


def test_audit_client_workspace_flags_missing_manifest_and_stale_ts(tmp_path: Path) -> None:
    dist_dir = tmp_path / "dist"
    dist_dir.mkdir()
    (dist_dir / "app.js").write_text("// no safety hooks\n", encoding="utf-8")

    cfg = MarionetteClientConfig(
        version=1,
        role="client",
        language="typescript",
        contract_source="missing/marionette.yaml",
    )
    violations = audit_client_workspace(tmp_path, cfg)
    rules = {v.rule for v in violations}
    assert "client-manifest-missing" in rules
    assert "client-safety-stop-missing" in rules
    assert "client-codegen-stale" in rules
