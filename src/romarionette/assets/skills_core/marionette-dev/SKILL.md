---
name: marionette-dev
description: >-
  Use when contributing to RoMarionette core, CLI, TUI, and repository guardrails
---

# Marionette Development Skill

## Trigger Scope

Activate when contributing to `RoMarionette` itself (`src/romarionette/`, `tests/`, `docs/`, or `.docker/`).

## Hard Constraints (Do / Don't)

- **Do** place all domain and orchestration logic in `src/romarionette/core/`; keep `cli/` and `tui/` as thin presentation shells.
- **Do** restrict `pyproject.toml` core `dependencies` to `typer`, `pydantic`, `ruamel.yaml`, and `jinja2`.
- **Do** use managed-block markers (`# >>> MARIONETTE MANAGED BLOCK >>>`) when patching user-owned files like `.gitignore` or `AGENTS.md`.
- **Don't** commit `.marionette/`, `.venv/`, logs, or push directly to `main`; branch as `<type>/<scope>-<short-topic>`.
- **Don't** duplicate logic across modules or leak domain rules into CLI commands.
- **Don't** cheat test tiers: Tier 2/3 tests MUST be black-box through `marionette_sim` (never direct robot imports or manual `.step()` loops); always disclose when a test runs on an offline/mock backend instead of live ROS 2/Gazebo.

## Reference Boilerplate

```python
from pathlib import Path


def load_domain_object(workspace_root: Path) -> Path:
    return workspace_root / "marionette.yaml"
```

## Required Verification Command

```bash
uv run ruff check src tests && uv run ruff format --check src tests && uv run pytest -q
```
