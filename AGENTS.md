# AGENTS.md — RoMarionette Engineering Guardrails

Read `docs/MASTER_PLAN.md` and `docs/ARCHITECTURE.md` first. Work on one phase/task at a time.

## 1. Hard Architectural Boundaries
- **Core vs. Views:** All business logic lives in `src/romarionette/core/`. `cli/` and `tui/` are thin presentation shells only.
- **Minimal Core Deps:** `pyproject.toml` core `dependencies` stay strictly `typer`, `pydantic`, `ruamel.yaml`, `jinja2`. Never add heavy libs (`textual`, `fastapi`, `torch`, `py-spy`, `memray`, `mcap`) to core deps.
- **Canonical Naming:** Preserve `romarionette` (pkg/CLI only — no `rmar` alias), `marionette.yaml`, `marionette-client.yaml`, `.marionette/`, `@marionette.covers`.
- **0.x Zero-Versioning:** Pre-1.0 releases use `0.x.0` for breaking API/layout changes and `0.x.y` for backwards-compatible fixes/additions.
- **Non-Destructive Patching:** Use managed-block patching (`# >>> marionette >>> ... # <<< marionette <<<` / `<!-- MARIONETTE:START --> ... <!-- MARIONETTE:END -->`) only when editing user files (`.gitignore`, `AGENTS.md`).
- **Sim-Time Only:** Zero `time.sleep()` in sim/test harnesses; use `/clock` sim-time.
- **Public-Repo Confidentiality:** `RoMarionette` is a public Apache-2.0 repo. Never commit private/internal workspace names, local host paths, proprietary assets, or external private repository identifiers in docs, code, tests, commits, or PRs.

## 2. Exact Verification Commands (Non-Selective — Run All Before Completion)
- **Lint & Format:**
  - `uv run ruff check src tests`
  - `uv run ruff format --check src tests`
- **Full Python Suites:**
  - `uv run pytest -v`
  - `uv run pytest -m integration -v`
  - `uv run pytest tests/tui/test_tui_pilot.py -v`
- **All 3 Example Workspaces:**
  - `uv run romarionette ready --path examples/warehouse_fleet_sample` & `refs sync`
  - `uv run romarionette ready --path examples/warehouse_python_client_sample` & `refs sync`
  - `uv run romarionette ready --path examples/warehouse_client_sample` & `refs sync`
  - `uv run romarionette audit --path examples/warehouse_fleet_sample`
  - `uv run romarionette coverage --path examples/warehouse_fleet_sample`
  - `uv run romarionette doctor --profile sim --path examples/warehouse_fleet_sample`
  - `uv run romarionette test --path examples/warehouse_fleet_sample --dry-run`
- **All Docker Compose Profiles:**
  - `docker compose -f .docker/docker-compose.yml run --rm dev uv run pytest -q`
  - `docker compose -f .docker/docker-compose.yml run --rm e2e`
  - `docker compose -f .docker/docker-compose.yml --profile client-ci run --rm client-ci`
  - `docker compose -f .docker/docker-compose.yml --profile ros-python-client run --rm ros-python-client-e2e`
  - `docker compose -f .docker/docker-compose.yml --profile ros run --rm ros-e2e`
  - `docker compose -f <file> --profile tui config --quiet` (root + all 3 example compose files)

## 3. Development Philosophy, TDD & Verification Gate
- **Testing & Integrity Rules:**
  - **Strict phase separation:** Never modify test files and production code in the same task unless explicitly told to do so.
  - **Stop and propose:** If an existing test appears outdated or contradicts the spec during an implementation task, STOP immediately without editing the test. Explain the conflict and wait for approval.
  - **No implementation shortcuts:** Never hardcode test fixture values, branch on test/CI environment variables (`PYTEST`, `CI`, `MOCK`), reference `chaos` / `odom_is_slipped` inside robot packages, or swallow errors with silent `except: pass`.
  - **Required verification:** Always run `./scripts/verify.sh` to validate changes. Do not run filtered test subsets to claim completion.
  - **Honest reporting:** In your final summary, list the exact files changed and any failing, skipped, or offline/mocked tests. Never claim a fix works if verification failed or was bypassed.
- **Master Plan as Single Source of Truth:** Keep `docs/MASTER_PLAN.md` updated with honest status (`DONE`, `IN PROGRESS`, `PLANNED`).
- **Finish What Was Planned:** Never implement helpers halfway and leave CLI/TUI/server/test wiring behind as "optional".
- **No Selective Testing:** Never cherry-pick a subset of tests and call work verified. Test dirty/outdated states (e.g., refreshing stale `.gitignore`/`AGENTS.md`, `refs sync` on robot & client examples, pressing every button on every TUI tab).
- **Inspect Real Side Effects on Disk:** Exit code `0` is never enough — inspect generated files (`.gitignore`, `AGENTS.md`, `.marionette/refs/INDEX.md`, `deps/`, `dist/`, artifacts) and `git status`.
- Every new module or behavior gets a **failing unit test first**.
- Mock subprocess and ROS/Gazebo calls so `RoMarionette`'s own test suite runs in seconds without Gazebo.
- Never weaken, skip, or delete a test or safety guard to make CI pass.
- **No Cheating Test Tiers:** Never label a direct-import unit test as `tier=2` or `tier=3`. Tier 2/3 tests MUST be 100% black-box via `marionette_sim` (zero direct robot node/controller imports or manual `.step()` loops inside the test body). Never present a mocked/offline test as live Gazebo/ROS 2 verification — explicitly disclose offline backends to the human.
- **Absolute Honesty on Failures:** Report every mistake, skipped path, or failure with exact **command, exit code, and root cause**, and plan/fix/re-verify from scratch.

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
