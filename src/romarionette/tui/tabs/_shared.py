"""Shared helpers for TUI tab view-models."""

from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError
from ruamel.yaml import YAMLError

from romarionette.core.workspace.schema import MarionetteConfig, load_workspace_config


def load_optional_config(workspace_root: Path) -> tuple[MarionetteConfig | None, str | None]:
    """Load ``marionette.yaml`` if present, returning ``(config, error_detail)``."""
    manifest_path = workspace_root / "marionette.yaml"
    if not manifest_path.is_file():
        return None, None
    try:
        return load_workspace_config(manifest_path), None
    except (OSError, ValidationError, ValueError, YAMLError) as exc:
        return None, str(exc)
