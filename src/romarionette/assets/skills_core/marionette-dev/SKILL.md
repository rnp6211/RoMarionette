---
name: marionette-dev
description: >-
  Use when contributing to RoMarionette core, CLI, TUI, pytest plugin, and
  repository guardrails
---

# Marionette Development Skill

## Trigger Scope

Activate when contributing to `RoMarionette` itself (`src/romarionette/`, `tests/`, `docs/`, `examples/`, or `.docker/`).

## Hard Constraints (Do / Don't)

- **Do** keep all domain and orchestration logic in `src/romarionette/core/`; keep `cli/`, `tui/`, `agent/`, and `pytest_plugin/` as thin shells.
- **Do** follow the modular layout:
  - `core/sim/`: `bridge.py`, `ros_backend.py`, `backends.py`, `chaos_session.py`, `sim_helper.py`, `sessions.py`, `hil.py`, `chaos/`
  - `core/workspace/`: `schema.py`, `patching.py`, `doctor.py`, `workspace.py`, `audit_ast.py`, `audit_rules.py`, `audit.py`, `codegen.py`, `refs.py`, `skills.py`, `integrity_hook.py`
  - `core/testing/`: `expectation_models.py`, `expectations.py`, `invariants.py`, `coverage.py`, `runner.py`, `orchestrator.py`, `compare_stats.py`, `compare.py`, `perception_eval.py`
  - `core/artifacts/evidence/`: `models.py`, `svg_perception.py`, `svg_sheet.py`, `raster_perception.py`, `raster.py`, `video.py`
  - `cli/`: `main.py`, `common.py`, `workspace.py`, `testing.py`, `agent.py`, `hardware.py`
- **Do** restrict `pyproject.toml` core `dependencies` to `typer`, `pydantic`, `ruamel.yaml`, and `jinja2`. Heavy libs live strictly in optional extras (`[tui]`, `[profiler]`, `[mcap]`, `[media]`, `[agent]`, `[all]`, `[dev]`).
- **Do** use managed-block markers (`# >>> marionette >>> ... # <<< marionette <<<` for `.gitignore` and `<!-- MARIONETTE:START --> ... <!-- MARIONETTE:END -->` for `AGENTS.md`/`CLAUDE.md`) when patching user-owned files.
- **Do** follow `0.x` zero-versioning: `0.x.0` minor bumps may make breaking API/layout changes; `0.x.y` patches stay backwards-compatible.
- **Don't** push directly to `main`; branch as `<type>/<scope>-<short-topic>` and squash-merge via PR.
- **Don't** commit `.marionette/`, `.venv/`, `.idea/`, secrets, or logs, and never commit private workspace names or host paths.
- **Don't** modify test files and production code in the same task unless explicitly instructed; always disclose offline/mocked backends honestly.

## Reference Boilerplate

```python
from pathlib import Path

from romarionette.core.workspace.workspace import detect_workspace_role


def manifest_for_workspace(workspace_root: Path) -> Path:
    role = detect_workspace_role(workspace_root)
    return workspace_root / ("marionette-client.yaml" if role == "client" else "marionette.yaml")
```

## Required Verification Command

```bash
uv run ruff check src tests examples && uv run ruff format --check src tests examples && uv run pytest -v
```
