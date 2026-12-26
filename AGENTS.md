# AGENTS.md — RoMarionette Engineering Guardrails

Read `docs/ARCHITECTURE.md` and the active phase plan first. Work on one phase/task at a time.

## 1. Hard Architectural Boundaries
- **Core vs. Views:** All business logic lives in `src/romarionette/core/`. `cli/` and `tui/` are thin presentation shells only.
- **Minimal Core Deps:** `pyproject.toml` core `dependencies` stay strictly `typer`, `pydantic`, `ruamel.yaml`, `jinja2`. Never add heavy libs (`textual`, `fastapi`, `torch`, `py-spy`, `memray`) to core deps.
- **Canonical Naming:** Preserve `romarionette` (pkg/CLI), `rmar` (alias), `marionette.yaml`, `marionette-client.yaml`, `.marionette/`, `@marionette.covers`.
- **Non-Destructive Patching:** Use managed-block patching (`# >>> MARIONETTE MANAGED BLOCK >>>`) only when editing user files (`.gitignore`, `AGENTS.md`).
- **Sim-Time Only:** Zero `time.sleep()` in sim/test harnesses; use `/clock` sim-time.

## 2. Exact Verification Commands
- **Lint & Format:**
  - `uv run ruff check src tests`
  - `uv run ruff format --check src tests`
- **Unit & Integration Tests:**
  - `uv run pytest -q`
- **Docker Parity (`dev` service):**
  - `docker compose -f .docker/docker-compose.yml run --rm dev uv run pytest -q`

## 3. TDD & Verification Gate
- Every new module or behavior gets a **failing unit test first**.
- Mock subprocess and ROS/Gazebo calls so `RoMarionette`'s own test suite runs in seconds without Gazebo.
- Never weaken, skip, or delete a test or safety guard to make CI pass.
- **No Cheating Test Tiers:** Never label a direct-import unit test as `tier=2` or `tier=3`. Tier 2/3 tests MUST be 100% black-box via `marionette_sim` (zero direct robot node/controller imports or manual `.step()` loops inside the test body). Never present a mocked/offline test as live Gazebo/ROS 2 verification — explicitly disclose offline backends to the human.
- Before claiming a pass, report the **exact command, exit code, and output summary**.

## 4. Git, Branches & PRs
- Never push or commit directly to `main`. Always branch from up-to-date `main`: `<type>/<scope>-<short-topic>` (e.g., `feat/phase0-bootstrap`, `fix/schema-priority`).
- Commit subjects: single short scoped conventional commit line (`feat(core): ...`, `fix(cli): ...`, `docs(spec): ...`, `chore(docker): ...`).
- Every PR targets `main`, uses `<type>(<scope>): <summary>`, fills out `.github/pull_request_template.md` (summary + scope + command evidence), and must pass `lint`, `test`, and `pr-check`.
- **Squash and merge only** — never merge commits; never merge your own PR without human approval.
- Never commit `.marionette/`, `.venv/`, `.idea/`, secrets, or logs.

## 5. Stop & Ask the Human When
- A phase acceptance gate is complete.
- A spec requirement conflicts with existing code.
- An existing test fails before your edits.
- A new core dependency appears to be needed.
