# Marionette (`RoMarionette`) — Architecture Overview

> **Canonical Project Reference:** See [MASTER_PLAN.md](MASTER_PLAN.md) for the complete capability matrix, permanent development discipline, and roadmap.

## 1. Identity & Canonical Naming

| Concept | Canonical Identifier |
| --- | --- |
| **Brand** | **Marionette** |
| **Repository** | `RoMarionette` |
| **Python Package** | `romarionette` (`src/romarionette/`) |
| **CLI Binary** | `romarionette` (alias `rmar`) |
| **Robot Manifest** | `marionette.yaml` (committed in robot workspace root) |
| **Client Manifest** | `marionette-client.yaml` (committed in client workspace root) |
| **Hidden Workspace State** | `.marionette/` (refs, core skills, generated outputs, artifacts — gitignored) |
| **Coverage Decorator** | `@marionette.covers(...)` |

## 2. Non-Negotiable Invariants

1. **Control Plane vs. Data Plane Split:** Marionette handles lifecycle, config sync, safety leases, Soft E-Stop, telemetry observation, and assertions. Target robot nodes own real-time DDS/sensor loops and never import `romarionette`.
2. **Sim-Time Only:** Zero `time.sleep()` in sim/test harnesses; coordinate on `/clock`.
3. **Zero-Rewrite Pluggability:** Integrates via `marionette.yaml` / `marionette-client.yaml` and managed-block patching (`# >>> marionette >>> ... # <<< marionette <<<` in `.gitignore`, `<!-- MARIONETTE:START --> ... <!-- MARIONETTE:END -->` in `AGENTS.md`).
4. **Thin Views, Shared Core:** All domain logic lives in `src/romarionette/core/`. `cli/`, `tui/`, `agent/`, and `pytest_plugin/` are thin shells.
5. **Potato-Friendly Core Deps:** `pyproject.toml` core `dependencies` stay strictly `typer`, `pydantic`, `ruamel.yaml`, `jinja2`. Heavy libs live strictly in optional extras (`[tui]`, `[profiler]`, `[agent]`, `[dev]`).

## 3. Repository Layout

```text
RoMarionette/
├── pyproject.toml
├── AGENTS.md
├── README.md
├── docs/ARCHITECTURE.md
├── .docker/
│   ├── Dockerfile
│   ├── Dockerfile.ros
│   └── docker-compose.yml
├── .github/workflows/ci.yml
├── examples/
│   ├── warehouse_fleet_sample/          # Two-robot ROS 2 Humble + Gazebo Fortress fleet
│   ├── warehouse_python_client_sample/  # Default Python GCS client (MarionetteHttpClient)
│   └── warehouse_client_sample/         # TypeScript GCS PWA (pure tsc ES modules)
├── src/romarionette/
│   ├── core/          # schema, workspace, refs, skills, codegen, audit, sim_bridge,
│   │                  # ros_backend, runner, harness, orchestrator, profiler, recorder,
│   │                  # perception_eval, reporter, coverage, chaos, exporter, ledger,
│   │                  # client_harness, client_sdk
│   ├── agent/         # safety, mock_agent, ros_gateway (LiveRos2AgentGateway), protocol, server
│   ├── pytest_plugin/ # plugin, markers (--marionette-tier/backend/progress/artifact-dir)
│   ├── cli/main.py    # Thin Typer shell
│   ├── tui/           # Optional Textual cockpit (Robot 5-tab + Client 4-tab)
│   └── assets/        # skills_core/ (11 skills) + Jinja2 templates/
└── tests/             # Fast mocked unit tests + integration/
```

## 4. Client Contract & Multi-Language Design

- `marionette-client.yaml` declares `role: client`, `language: python | typescript | generic` (default `python`), `generated_dir: "src/generated"`, and `contract_source`.
- `romarionette sync` always emits universal **`marionette.contract.json`** (`config_sha256`, `topics`, `models`, `robots`, `subsystems`), plus `marionette.types.ts` + `marionette.client.ts` when `language == "typescript"`.
- Python clients use the stdlib-only `MarionetteHttpClient` (`src/romarionette/core/client_sdk.py`).
- Web clients run strict TypeScript compiled directly with `tsc` into gitignored `dist/` ES modules.

## 5. Agent Safety & Live ROS 2 Gateway

- Single-operator `ControlLease` (`READ_ONLY` by default).
- 50 ms background dead-man watchdog trips `SAFE_IDLE` and zeros `/cmd_vel` on heartbeat expiry.
- Abrupt WebSocket disconnect immediately revokes the active lease and zeros `/cmd_vel`.
- Priority `SOFT E-STOP` from any operator latches `E_STOP` and zeros `/cmd_vel`.
- Under `--profile sim|hw`, `server.py` automatically wires `LiveRos2AgentGateway` when `rclpy` is available (graceful fallback when absent).

## 6. Verification, Profiling & Forensic Artifact Bundles

Every `pytest` run with `--marionette-artifact-dir <dir>` produces a self-contained bundle:
- `diagnosis.json` — Automated failure classification (`HEALTHY`, `TOPIC_MISSING`, `CLOCK_STALL`, `DRIFT_EXCEEDED`, `POSE_CONVERGENCE`, `BUDGET_BREACH`, `ROS_LOG_ERROR`).
- `summary.json`, `metrics.json`, `forensics.json` (with `pose_history` ring buffer, `last_cmd_vel`, `topic_counts`, `topic_hz`).
- `timeline.jsonl` — Sim-time ordered stage/step/heartbeat events (5s default wall heartbeat).
- `rosout.log` & `sim.log` — Live ROS 2 `/rosout` logs and Gazebo/bridge stdout+stderr.
- `profiles/` — `telemetry.csv`, `summary.json`, `heap_summary.json`, `cpu_profile.txt`, `cpu_flamegraph.svg`, `rss_cpu_timeline.svg`.
- `report.html` & `junit.xml`.

## 7. Core Skills (`src/romarionette/assets/skills_core/`)

Bundled skills hydrated to `.marionette/skills/core/` on `romarionette ready`:
`artifact_debugging.md`, `client_web.md`, `control.md`, `marionette_dev.md`, `marionette_guide.md`, `missions.md`, `models_inspo.md`, `movement.md`, `navigation.md`, `testing.md`, `vision.md`.
