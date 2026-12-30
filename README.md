# RoMarionette

**RoMarionette** is a control plane, deterministic sim-time verification harness, profiler, static auditor, 6-domain chaos engine, hardware exporter, and client bridge for ROS 2 robotics. It keeps robot runtime stacks decoupled from orchestration, testing, profiling, and field Ground Control Station (GCS) tooling.

> **Versioning (`0.x` Zero-Versioning):** RoMarionette is currently pre-1.0 (`0.1.0`). Minor releases (`0.x.0`) may introduce breaking API or layout changes while we iterate toward `1.0`. Patch releases (`0.x.y`) stay backwards-compatible.

---

## Core Philosophy

- **Control Plane vs. Data Plane Split:** Target robot nodes never `import romarionette`. Integration happens cleanly via `marionette.yaml` / `marionette-client.yaml` and idempotent managed-block patching (`.gitignore`, `AGENTS.md`, `CLAUDE.md`).
- **Bucketed Workspace Layout:** ROS 2 packages live under `src/shared/`, `src/sim/`, or per-robot buckets (`src/<robot>/`, one per robot in `robots:`). Only `src/sim/` may depend on Gazebo.
- **Sim-Time Only:** Zero `time.sleep()` in sim/test harnesses; all waits and fault windows bind to `/clock` sim-time.
- **Expectation-vs-Reality Verification:** Tier 2 and Tier 3 tests are strictly black-box via `marionette_sim` (`isolation_scope`, `step()`, `expect.*`, `run_sequence()`) and emit self-contained forensic bundles (`diagnosis.json`, `evidence_sheet.svg`/`.png`/`.mp4`, `profiles/*`, `failure_clip.mcap`).
- **Minimal Core Dependencies:** Core `dependencies` stay strictly `typer`, `pydantic`, `ruamel.yaml`, `jinja2`. Heavy libraries live strictly in optional extras.

---

## Installation

Because RoMarionette is not yet published on PyPI, install it directly from GitHub using `uv` or `pip`.

### Base Install (Core CLI, Test Harness, Audit & Hardware Export)

```bash
# Into a project managed by uv
uv add "romarionette @ git+https://github.com/rnp6211/RoMarionette.git@v0.1.0"

# Or standalone CLI tool / pip
uv tool install "git+https://github.com/rnp6211/RoMarionette.git@v0.1.0"
pip install "romarionette @ git+https://github.com/rnp6211/RoMarionette.git@v0.1.0"
```

### Install with Selective Extras

Available optional extras: `tui`, `profiler`, `mcap`, `media`, `agent`, `all`, `dev`.

```bash
uv add "romarionette[tui,agent,profiler] @ git+https://github.com/rnp6211/RoMarionette.git@v0.1.0"
pip install "romarionette[tui,media,mcap] @ git+https://github.com/rnp6211/RoMarionette.git@v0.1.0"
```

### Install Everything (`[all]`)

```bash
uv add "romarionette[all] @ git+https://github.com/rnp6211/RoMarionette.git@v0.1.0"
pip install "romarionette[all] @ git+https://github.com/rnp6211/RoMarionette.git@v0.1.0"
```

### Local Contributor Setup

```bash
uv python install 3.11
uv sync --extra dev
uv run romarionette --help
```

---

## Step-by-Step Migration Guide (Existing ROS 2 Project)

1. **Install RoMarionette** into your repo (base, selective extras, or `[all]` above).
2. **Adopt the bucketed workspace layout** under `src/`:
   - `src/shared/` — common messages/pure utilities (no Gazebo deps)
   - `src/sim/` — Gazebo worlds, launch files, `ros_gz_bridge`
   - `src/<robot>/` — deployable per-robot packages (one bucket per robot in `robots:`)
3. **Initialize workspace scaffolding:**
   ```bash
   romarionette init --role robot --target humble-fortress
   # For companion GCS / client repos:
   romarionette init --role client --lang python   # or --lang typescript
   ```
4. **Configure `marionette.yaml`:** Declare `topics:`, `subsystems:` + `contracts:`, optional `chaos.profiles:`, `models:`, `refs.sources:`, and `robots:`. Use `examples/warehouse_fleet_sample/marionette.yaml` (mirrored to `.marionette/refs/romarionette/examples/`) as a template.
5. **Hydrate refs, bundled skills, SSoT codegen, and verify health:**
   ```bash
   romarionette ready
   romarionette sync
   romarionette doctor --profile sim
   ```
6. **Audit & add layered verification:**
   ```bash
   romarionette audit
   romarionette coverage
   romarionette test --tier unit
   romarionette test --tier 1
   ```
7. **Adopt Docker blueprints:** Copy/adapt `.marionette/refs/romarionette/docker/` (`Dockerfile`, `Dockerfile.ros`, `docker-compose.yml`) for reproducible `dev`, `e2e`, `ros-e2e`, `client-ci`, and `tui` workflows.
8. **Export & deploy hardware:**
   ```bash
   romarionette doctor --profile hw --robot <id>
   romarionette export --all --format bundle --verify
   romarionette deploy --all --dry-run
   romarionette pipeline --stages preflight,sim,hil,export,deploy --format docker
   ```

See `.agents/skills/marionette-guide/SKILL.md` for the full migration playbook and agent rules.

---

## CLI Commands (`romarionette`)

Running `romarionette` with no arguments launches the interactive Textual TUI cockpit (**6-tab Robot**: `Control`, `Tests`, `Profiler`, `Artifacts`, `Hardware`, `Dev & Refs`; **4-tab Client**: `Control`, `Endpoints`, `TS & Dist`, `Dev & Skills`). Press `Ctrl+O` inside `Tests` or `Hardware` to open native option modals with live command preview.

| Command | Purpose |
| --- | --- |
| `romarionette` / `romarionette ui` | Launch the Textual cockpit (6-tab Robot or 4-tab Client) |
| `romarionette init [--role robot\|client] [--lang ...] [--ready]` | Initialize `marionette.yaml` or `marionette-client.yaml`, patch `.gitignore`, `AGENTS.md`, & `CLAUDE.md` |
| `romarionette ready [--ci] [--with-client]` | Hydrate refs (ROS, `deps/`, CLI ref, Docker, 3 examples), sync all 16 skills, run codegen, and run `doctor` |
| `romarionette doctor [--profile sim\|hw] [--robot <id>]` | Verify Python, ROS, manifests, managed blocks, skills, SSoT freshness, and hardware probes |
| `romarionette sync` | Compile SSoT manifests into ROS YAMLs, `marionette_topics.py`, MCU `.h`, `marionette.contract.json`, TS bindings |
| `romarionette skills list\|sync\|check` | Inspect, sync, or CI-check `.agents/skills/` and `.claude/skills/` mirrors |
| `romarionette refs sync [--target <p>]` | Sync read-only ROS/Gazebo refs, `deps/`, `CLI_REFERENCE.md`, Docker blueprints, and 3 example projects |
| `romarionette audit [--changed]` | Run static AST, QoS, SDF collision, bucket boundary, and anti-cheat checks |
| `romarionette test [--tier ...] [--chaos ...] [--render-media]` | Run deterministic wave-scheduled tests with profiling & forensic artifact bundles |
| `romarionette compare [--base-ref/--cand-ref\|--chaos-a/--chaos-b]` | Interleaved statistical A/B comparison (Student-t 95% CI, offline `--base-dir`/`--cand-dir`) |
| `romarionette render <bundle_dir> [--format png\|mp4\|all]` | Offline render `evidence_sheet.png` and/or `evidence.mp4` from saved raw frames |
| `romarionette coverage` | Verify every `marionette.yaml` contract is covered at or below `required_tier` |
| `romarionette replay <clip> [--limit N]` | Replay recorded event/MCAP clips |
| `romarionette harvest <artifact_dir> [--dest ...]` | Deduplicate and copy anomaly snapshots for retraining |
| `romarionette agent [--profile sim\|hw] [--chaos ...]` | Start live Agent HTTP/WS gateway (auto-wires `LiveRos2AgentGateway` when `rclpy` is available) |
| `romarionette mock-agent [--serve] [--bag ...]` | Start lightweight synthetic/bag replay Agent for client development |
| `romarionette client dev [--target <url>]` | Local client development helper |
| `romarionette export --robot <id>\|--all --format bundle\|docker [--verify-arch]` | Export isolated hardware bundle or Docker context with `udev` rules & SHA-256 checksums |
| `romarionette deploy --robot <id>\|--all [--execute] [--rollback]` | Rootless atomic SSH deploy with rollback & remote health check |
| `romarionette pipeline [--stages ...] [--merge-bundles ...]` | Continuous Sim → HIL → Export → Deploy pipeline and offline multi-robot bundle merge |
| `romarionette guard-hook [--format ...]` | Evaluate cross-agent PreToolUse anti-cheat hook payload from stdin |

---

## Docker Environment & Compose Profiles

RoMarionette ships reusable Docker blueprints in `.docker/` (`Dockerfile`, `Dockerfile.ros`, `docker-compose.yml`) and per-example `docker-compose.yml` files — all automatically mirrored to `.marionette/refs/romarionette/docker/` and `.marionette/refs/romarionette/examples/` during `romarionette refs sync`.

| Profile / Service | Command | Purpose |
| --- | --- | --- |
| `dev` | `docker compose -f .docker/docker-compose.yml run --rm dev uv run pytest -q` | Fast Gazebo-free unit test & lint parity |
| `e2e` | `docker compose -f .docker/docker-compose.yml run --rm e2e` | Integration suite + headless Textual TUI pilot tests |
| `mock-agent` | `docker compose -f .docker/docker-compose.yml --profile e2e up mock-agent` | Synthetic/bag replay Agent on `http://localhost:8081` |
| `ros-e2e` | `docker compose -f .docker/docker-compose.yml --profile ros run --build --rm ros-e2e` | Live ROS 2 Humble + Gazebo Fortress Tier 2 & Tier 3 E2E with forensic artifacts |
| `ros-client` | `docker compose -f .docker/docker-compose.yml --profile ros-client up --build` | Live Gazebo Fortress + Agent + pure `tsc` GCS website at `http://localhost:8081` |
| `ros-python-client` | `docker compose -f .docker/docker-compose.yml --profile ros-python-client run --build --rm ros-python-client-e2e` | Live Python GCS Client ↔ Gazebo Fortress interop E2E |
| `client-ci` | `docker compose -f .docker/docker-compose.yml --profile client-ci run --rm client-ci` | Node C0 contract tests for the TypeScript client |
| `tui` | `docker compose -f .docker/docker-compose.yml --profile tui run --rm tui` | Standalone containerized Textual cockpit |

---

## Repository Navigation

```text
RoMarionette/
├── src/romarionette/
│   ├── core/          # Domain logic: workspace/, sim/, testing/, artifacts/, hardware/, client/
│   ├── cli/           # Thin Typer CLI: main.py, common.py, workspace.py, testing.py, agent.py, hardware.py
│   ├── tui/           # Optional Textual cockpit: 6-tab Robot + 4-tab Client + CLI-option modals
│   ├── agent/         # ControlLease, 50ms dead-man watchdog, LiveRos2AgentGateway, FastAPI/WS server
│   ├── pytest_plugin/ # plugin.py, assertions.py, markers.py
│   └── assets/        # 16 bundled skills_core/marionette-*/SKILL.md + Jinja2 templates/
├── examples/
│   ├── warehouse_fleet_sample/         # Two-robot ROS 2 Humble + Gazebo Fortress fleet
│   ├── warehouse_python_client_sample/ # Stdlib Python GCS client (MarionetteHttpClient)
│   └── warehouse_client_sample/        # TypeScript GCS PWA (pure tsc ES modules)
├── .docker/           # Reusable Dockerfile, Dockerfile.ros, docker-compose.yml
├── scripts/verify.sh  # Full non-selective verification gate
├── docs/              # ARCHITECTURE.md, MASTER_PLAN.md
└── tests/             # Mirrored unit, CLI, TUI pilot, E2E, and integration suites
```

## Documentation & Policies

- Master plan & capability matrix: [docs/MASTER_PLAN.md](docs/MASTER_PLAN.md)
- Changelog: [CHANGELOG.md](CHANGELOG.md)
- Architecture overview: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- Contribution workflow, branching & `0.x` versioning: [CONTRIBUTING.md](CONTRIBUTING.md)
- Agent operating guidelines: [AGENTS.md](AGENTS.md)
- License (Apache-2.0): [LICENSE](LICENSE)
